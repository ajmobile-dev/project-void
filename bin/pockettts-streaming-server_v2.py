#!/usr/bin/env python3





import asyncio
import copy
import os
import queue
import re
import socket
import threading
import time
from collections.abc import Generator, Iterable
from pathlib import Path

import numpy as np
import Pyro5.api
import sounddevice as sd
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


@Pyro5.api.expose
class TTSService:
    def __init__(self, voice_dir: str = "/python/voice_safetensors"):
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"[TTS] Staging Pocket-TTS model onto {self.device}...")

        self.model = TTSModel.load_model()
        if hasattr(self.model, "to"):
            self.model.to(self.device)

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

    def stream_generator_speech(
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
        #elapsed_seconds = int(round(time.monotonic() - start_time))



if __name__ == "__main__":
    port = 5180
    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=port)

    tts_service = TTSService()
    daemon_uri = (
        str(daemon.register(obj_or_class=tts_service, objectId="tts"))
        .lower()
        .replace("0.0.0.0", socket.gethostname())
    )

    print(f"\n[DAEMON READY] {daemon_uri}")
    print(f"Kill command: kill -9 {os.getpid()}\n")
    daemon.requestLoop()
