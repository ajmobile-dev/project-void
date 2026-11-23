#!/usr/bin/env python3

import asyncio
import base64
import copy
import queue
import re
import threading
import time
from collections.abc import Generator, Iterable
from pathlib import Path
import numpy as np
import sounddevice
import torch
from pocket_tts import TTSModel
from torch import Tensor
from _shell import basename, listFiles

# Default voice catalog built into Kyutai Pocket-TTS
_DEFAULT_VOICES: list[str] = [
    "alba", "anna", "azelma", "bill_boerst", "caro_davy", "charles",
    "cosette", "eponine", "eve", "fantine", "george", "jane", "jean",
    "javert", "marius", "mary", "michael", "paul", "peter_yearsley",
    "stuart_bell", "vera"
]

# Regex for splitting/buffering streaming text on natural prosody boundaries
_CLAUSE_BOUNDARY_RE = re.compile(r"([.!?;:\n]+(?:\s+|$)|,\s+)")



collected:list[str] = []

class TTSServer:
    def __init__(self, voice_dir: str = "/python/voice_safetensors"):
        self._playback_lock = threading.Lock()
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"[TTS] Staging Pocket-TTS model onto {self.device}...")

        self.model = TTSModel.load_model()
        #if hasattr(self.model, "to"): self.model.to(self.device)

        self.sample_rate = getattr(self.model, "sample_rate", 24000)
        print(f"[TTS] Pocket-TTS ready. Sample rate: {self.sample_rate} Hz")

        # Voice state resolution method
        self._get_voice_state = (
            getattr(self.model, "get_state_for_audio_prompt", None)
            or getattr(self.model, "get_stats_for_audio_prompt")
        )

        # Dictionary to store pre-computed voice conditioning states
        self.system_voices: dict[str, dict[str, Tensor]] = {}
        # Alias self.profiles for backward-compatibility with inspection clients
        self.profiles = self.system_voices

        # Preload default and custom safetensor voice profiles
        self.voice_dir = voice_dir
        self._preload_all_voices()

    def _preload_all_voices(self):
        safetensors_files = []
        if Path(self.voice_dir).exists():
            safetensors_files = listFiles(self.voice_dir, ".safetensors")
        else:
            print(f"[WARN] Custom voice directory not found: {self.voice_dir}")

        all_voice_targets = _DEFAULT_VOICES + safetensors_files

        async def _load_voice_task(target: str):
            if target in _DEFAULT_VOICES:
                v_name = target.lower()
            else:
                v_name = basename(target, True).lower()

            try:
                state = self._get_voice_state(target)
                self.system_voices[v_name] = state
                print(f"[TTS] Pre-loaded voice state: '{v_name}'")
            except Exception as e:
                print(f"[ERROR] Failed to load voice state '{target}': {e}")

        async def _preload_runner():
            tasks = [_load_voice_task(v) for v in all_voice_targets]
            await asyncio.gather(*tasks)

        asyncio.run(_preload_runner())
        print(f"[TTS] Ready with {len(self.system_voices)} preloaded voice profiles.")

    def _resolve_voice_state(self, voice_name: str) -> dict[str, Tensor]:
        """Resolves and returns a clean copy of the voice conditioning state."""
        v_name = voice_name.lower()

        if v_name in self.system_voices:
            model_state = self.system_voices[v_name]
        else:
            try:
                print(f"[TTS] Voice '{v_name}' not preloaded, trying dynamic resolution...")
                model_state = self._get_voice_state(v_name)
                self.system_voices[v_name] = model_state
            except Exception:
                available = sorted(list(self.system_voices.keys()))
                raise KeyError(f"Voice '{v_name}' not found. Available: {available}")

        # Deepcopy tensors so in-place KV cache updates don't corrupt cached states
        return copy.deepcopy(model_state)

    def _iter_normalized_pcm(self, model_state: dict[str, Tensor], text: str) -> Generator[np.ndarray, None, None]:
        """Internal helper that yields 1D float32 numpy arrays from Pocket-TTS."""
        chunks = self.model.generate_audio_stream(
            model_state=model_state,
            text_to_generate=text,
        )

        for chunk in chunks:
            if isinstance(chunk, torch.Tensor):
                chunk = chunk.detach().cpu().numpy()

            chunk = np.asarray(chunk, dtype=np.float32)

            if chunk.ndim > 1:
                chunk = chunk.squeeze()

            if chunk.size == 0:
                continue

            yield chunk

    def stream_speech(self, text: str, voice_name: str):
        """
        Streams generated audio chunks as raw float32 byte buffers over Pyro5.
        Signature matches XTTS-v2 for full backward-compatibility.
        """
        model_state = self._resolve_voice_state(voice_name)

        for chunk in self._iter_normalized_pcm(model_state, text):
            # Yield raw 32-bit float PCM bytes identical to XTTS-v2 stream
            yield chunk.tobytes()

    def stream_speech_generator(
        self,
        texts: Generator[str, None, None] | Iterable[str],
        voice: str,
    ):
        """
        Consumes yielded text segments from `texts`, converts them to speech
        using `voice`, streams the audio seamlessly to the local speakers
        using a continuous hardware output stream and lookahead synthesis queue,
        and returns the total elapsed time in seconds as an int.
        """
        start_time = time.monotonic()
        base_model_state = self._resolve_voice_state(voice)

        # Queue holds float32 numpy chunks; None is the sentinel for completion
        audio_queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=64)
        synthesis_error: list[BaseException] = []

        def _coalesce_text_stream(raw_stream: Iterable[str]) -> Generator[str, None, None]:
            """
            Coalesces arbitrary token/chunk yields into speakable clauses so
            Pocket-TTS maintains natural prosody without micro-stutters, while
             immediately passing through full sentences if `texts` already yields sentences.
            """
            buffer = ""
            for piece in raw_stream:
                if not piece:
                    continue
                buffer += piece
                parts = _CLAUSE_BOUNDARY_RE.split(buffer)
                # _CLAUSE_BOUNDARY_RE.split returns [text, delim, text, delim, remainder]
                if len(parts) > 1:
                    for i in range(0, len(parts) - 1, 2):
                        clause = (parts[i] + parts[i + 1]).strip()
                        if clause:
                            yield clause
                    buffer = parts[-1]

            remainder = buffer.strip()
            if remainder:
                yield remainder

        def _producer():
            try:
                for segment in _coalesce_text_stream(texts):
                    # Give each synthesized clause a clean copy of the voice state
                    segment_state = copy.deepcopy(base_model_state)
                    for pcm_chunk in self._iter_normalized_pcm(segment_state, segment):
                        audio_queue.put(pcm_chunk)
            except BaseException as exc:
                synthesis_error.append(exc)
            finally:
                audio_queue.put(None)

        producer_thread = threading.Thread(target=_producer, daemon=True)
        producer_thread.start()

        # Open a single continuous float32 audio stream to the local speakers
        # so sequential text chunks play back-to-back with zero gap/click.
        while True:
            chunk = audio_queue.get()
            if chunk is None:
                break
            yield chunk

        producer_thread.join()

        if synthesis_error:raise synthesis_error[0]

    def stream(
            self,
            texts: Generator[str, None, None] | Iterable[str],
            voice: str,
            collected: list[str] | None = None,
            split_clauses: bool = True,
    ) -> Generator[np.ndarray, None, int]:
        """
        Consumes yielded text segments from `texts`, converts them to speech
        using `voice`, and yields normalized float32 PCM audio chunks as they
        are synthesized using a lookahead background thread.

        Returns the total elapsed time in seconds as an int (accessible via
        StopIteration.value when using `yield from`).
        """
        start_time = time.monotonic()
        base_model_state = self._resolve_voice_state(voice)

        # Queue holds float32 numpy chunks; None is the sentinel for completion
        audio_queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=64)
        synthesis_error: list[BaseException] = []
        stop_event = threading.Event()

        def _coalesce_text_stream(raw_stream: Iterable[str]) -> Generator[str, None, None]:
            """
            Coalesces arbitrary token/chunk yields into speakable clauses so
            Pocket-TTS maintains natural prosody without micro-stutters, while
            immediately passing through full sentences if `texts` already yields sentences.
            """
            buffer = ""
            for piece in raw_stream:
                if stop_event.is_set():
                    return
                if not piece:
                    continue

                if collected is not None:
                    collected.append(piece)

                if not split_clauses:
                    clean = piece.strip()
                    if clean:
                        yield clean
                    continue

                buffer += piece
                parts = _CLAUSE_BOUNDARY_RE.split(buffer)
                # _CLAUSE_BOUNDARY_RE.split returns [text, delim, text, delim, remainder]
                if len(parts) > 1:
                    for i in range(0, len(parts) - 1, 2):
                        clause = (parts[i] + parts[i + 1]).strip()
                        if clause:
                            yield clause
                    buffer = parts[-1]

            remainder = buffer.strip()
            if remainder and not stop_event.is_set():
                yield remainder

        def _producer() -> None:
            try:
                for segment in _coalesce_text_stream(texts):
                    if stop_event.is_set():
                        break
                    # Give each synthesized clause a clean copy of the voice state
                    segment_state = copy.deepcopy(base_model_state)
                    for pcm_chunk in self._iter_normalized_pcm(segment_state, segment):
                        while not stop_event.is_set():
                            try:
                                audio_queue.put(pcm_chunk, timeout=0.1)
                                break
                            except queue.Full:
                                continue
                        if stop_event.is_set():
                            break
            except BaseException as exc:
                synthesis_error.append(exc)
            finally:
                # Always send the completion sentinel so the consumer never deadlocks
                while not stop_event.is_set():
                    try:
                        audio_queue.put(None, timeout=0.1)
                        break
                    except queue.Full:
                        continue

        producer_thread = threading.Thread(target=_producer, daemon=True)
        producer_thread.start()

        try:
            while True:
                chunk = audio_queue.get()
                if chunk is None:
                    break
                yield chunk
        finally:
            # Signal the producer to halt if the caller breaks out of the generator early
            stop_event.set()
            producer_thread.join(timeout=1.0)

        if synthesis_error:
            raise synthesis_error[0]

        return int(time.monotonic() - start_time)


    def play_audio(self, text: str, voice: str, emotion: str = "neutral"):
        sample_rate = 24000
        audio_queue = queue.Queue()
        finished = threading.Event()

        def playback_worker():
            with self._playback_lock:
                prebuffer = []
                while len(prebuffer) < 2 and not finished.is_set():
                    try:
                        chunk = audio_queue.get(timeout=0.05)
                        prebuffer.append(chunk)
                    except queue.Empty:
                        continue

                with sounddevice.OutputStream(samplerate=sample_rate, channels=1, dtype='float32', blocksize=1024) as stream_out:
                    for chunk in prebuffer:
                        stream_out.write(chunk)

                    while not finished.is_set() or not audio_queue.empty():
                        try:
                            chunk = audio_queue.get(timeout=0.1)
                            stream_out.write(chunk)
                        except queue.Empty:
                            continue

        player_thread = threading.Thread(target=playback_worker, daemon=True)
        player_thread.start()

        for chunk_bytes in self.stream_speech(text, voice):
            if isinstance(chunk_bytes, dict) and "data" in chunk_bytes:
                chunk_bytes = base64.b64decode(chunk_bytes["data"])

            audio_chunk = np.frombuffer(chunk_bytes, dtype=np.float32)
            audio_queue.put(audio_chunk)

        finished.set()
        player_thread.join()

    def stream_audio(
        self,
        texts: Generator[str, None, None],
        voice: str = "alba",
        emotion: str = "neutral",
        _async: bool = False,
    ) -> str:
        sample_rate = 24000
        text_queue: queue.Queue[str | None] = queue.Queue()
        audio_queue: queue.Queue[np.ndarray] = queue.Queue()
        synthesis_finished = threading.Event()
        synthesized_segments: list[str] = []

        # 1. Playback Worker: keeps a single OutputStream open across all clauses
        def playback_worker():
            with self._playback_lock:
                prebuffer = []
                while len(prebuffer) < 2 and not synthesis_finished.is_set():
                    try:
                        chunk = audio_queue.get(timeout=0.05)
                        prebuffer.append(chunk)
                    except queue.Empty:
                        continue

                with sounddevice.OutputStream(samplerate=sample_rate, channels=1, dtype='float32', blocksize=1024) as stream_out:
                    for chunk in prebuffer:
                        stream_out.write(chunk)

                    while not synthesis_finished.is_set() or not audio_queue.empty():
                        try:
                            chunk = audio_queue.get(timeout=0.1)
                            stream_out.write(chunk)
                        except queue.Empty:
                            continue

        # 2. Synthesis Worker: pulls buffered clauses and streams audio via Pyro5
        def synthesis_worker():
            try:
                while True:
                    clause = text_queue.get()
                    if clause is None:  # Sentinel value reached
                        break

                    for chunk_bytes in self.stream_speech(clause, voice):
                        if isinstance(chunk_bytes, dict) and "data" in chunk_bytes:
                            chunk_bytes = base64.b64decode(chunk_bytes["data"])

                        audio_chunk = np.frombuffer(chunk_bytes, dtype=np.float32)
                        if audio_chunk.size > 0:
                            audio_queue.put(audio_chunk)
            finally:
                synthesis_finished.set()

        # When _async=True, use non-daemon threads so background playback isn't
        # abruptly killed if the main thread finishes immediately after returning.
        is_daemon = not _async
        player_thread = threading.Thread(target=playback_worker, daemon=is_daemon)
        synth_thread = threading.Thread(target=synthesis_worker, daemon=is_daemon)
        player_thread.start()
        synth_thread.start()

        # 3. Text Accumulator: coalesces tokens into natural clauses for smooth prosody
        punctuation_split = re.compile(r'([.!?;:\n]+(?:\s+|$)|,\s+)')
        buffer = ""
        first_chunk_sent = False

        for item in texts:
            if not item:
                continue

            if buffer and not buffer[-1].isspace() and not item[0].isspace():
                buffer += " " + item
            else:
                buffer += item

            # Flush complete clauses/sentences immediately
            while True:
                match = punctuation_split.search(buffer)
                if not match:
                    break

                split_idx = match.end()
                candidate = buffer[:split_idx].strip()

                min_words = 2 if not first_chunk_sent else 4
                if len(candidate.split()) >= min_words or "\n" in buffer[:split_idx]:
                    if any(c.isalnum() for c in candidate):
                        text_queue.put(candidate)
                        synthesized_segments.append(candidate)
                        first_chunk_sent = True
                    buffer = buffer[split_idx:]
                else:
                    break

            # Soft fallback for long unpunctuated stretches
            words = buffer.split()
            max_words = 8 if not first_chunk_sent else 18
            if len(words) >= max_words:
                last_space = buffer.rfind(" ")
                if last_space > 0:
                    candidate = buffer[:last_space].strip()
                    if any(c.isalnum() for c in candidate):
                        text_queue.put(candidate)
                        synthesized_segments.append(candidate)
                        first_chunk_sent = True
                    buffer = buffer[last_space + 1:]

        # Flush any remaining text in the buffer
        remainder = buffer.strip()
        if remainder and any(c.isalnum() for c in remainder):
            text_queue.put(remainder)
            synthesized_segments.append(remainder)

        # Signal synthesis worker that no more clauses are coming
        text_queue.put(None)

        # Only block on synthesis and playback completion if _async is False
        if not _async:
            synth_thread.join()
            player_thread.join()

        return " ".join(synthesized_segments)