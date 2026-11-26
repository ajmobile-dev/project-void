#!/usr/bin/env python3
"""ClaudeServer - Streamlined Cloud Gateway + Async Google TTS Speaker Pipeline

Hardware-independent Pyro5 service routing LLM, streaming, and multimodal
vision/video requests to the Anthropic Claude Messages API (anthropic SDK v2.x),
with an async Claude -> Google Gemini TTS -> local default speakers pipeline.
"""

import argparse
import asyncio
import base64
import json
import os
import random
import re
import signal
import socket
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Generator

import anthropic
from google import genai
from google.genai import types as genai_types
import numpy
from PIL import Image
import Pyro5.api
import sounddevice
import soundfile


# ---------------------------------------------------------------------------
# Google TTS Prebuilt Voices (No Default — Required via -voice)
# ---------------------------------------------------------------------------
GOOGLE_TTS_VOICES: dict[str, str] = {
    "Achernar": "Female",
    "Achird": "Male",
    "Algenib": "Male",
    "Algieba": "Male",
    "Alnilam": "Male",
    "Aoede": "Female",
    "Autonoe": "Female",
    "Callirrhoe": "Female",
    "Charon": "Male",
    "Despina": "Female",
    "Enceladus": "Male",
    "Erinome": "Female",
    "Fenrir": "Male",
    "Gacrux": "Female",
    "Iapetus": "Male",
    "Kore": "Female",
    "Laomedeia": "Female",
    "Leda": "Female",
    "Orus": "Male",
    "Puck": "Male",
    "Pulcherrima": "Female",
    "Rasalgethi": "Male",
    "Sadachbia": "Male",
    "Sadaltager": "Male",
    "Schedar": "Male",
    "Sulafat": "Female",
    "Umbriel": "Male",
    "Vindemiatrix": "Female",
    "Zephyr": "Female",
    "Zubenelgenubi": "Male",
}

_VOICE_LOOKUP: dict[str, str] = {name.lower(): name for name in GOOGLE_TTS_VOICES}

# Sentence/clause splitting helpers for low-latency TTS streaming
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\n])\s+")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[,;:])\s+")
_SAMPLE_RATE_RE = re.compile(r"rate=(\d+)")


def format_available_voices() -> str:
    lines = [f"Available Google TTS voices ({len(GOOGLE_TTS_VOICES)}):"]
    for name, gender in GOOGLE_TTS_VOICES.items():
        lines.append(f"  - {name:<15} ({gender})")
    return "\n".join(lines)


def resolve_voice(voice_name: str | None) -> str:
    if not voice_name:
        raise ValueError("Missing required -voice parameter.")
    canonical = _VOICE_LOOKUP.get(voice_name.strip().lower())
    if not canonical:
        raise ValueError(f"Unknown voice '{voice_name}'.")
    return canonical


# ---------------------------------------------------------------------------
# Process & Signal Lifecycle Guards
# ---------------------------------------------------------------------------
def force_terminate_hook(exctype, value, tb):
    print("--- CRITICAL EXCEPTION: FORCING TERMINATION ---", file=sys.stderr)
    traceback.print_exception(exctype, value, tb)
    os._exit(1)


sys.excepthook = force_terminate_hook
_init_time = time.time()


def handle_exit(sig, frame):
    print(f"\nSignal {sig} received. Terminating gracefully.")
    os._exit(0)


signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
signal.signal(signal.SIGQUIT, handle_exit)


# ---------------------------------------------------------------------------
# Telemetry Helpers
# ---------------------------------------------------------------------------
def getTotalRuntime(start: float, _message: str | None = None) -> str:
    minutes, seconds = divmod(time.time() - start, 60)
    if _message:
        return f"{_message} completed in {int(minutes)} minutes, {int(seconds):02d} seconds"
    return f"{int(minutes)} minutes and {int(seconds):02d} seconds"


def printTotalRuntime(start: float, _message: str | None = None) -> None:
    print(getTotalRuntime(start, _message))


@contextmanager
def silence_annoying_logging():
    devnull = os.open(os.devnull, os.O_WRONLY)
    old_stderr = os.dup(sys.stderr.fileno())
    os.dup2(devnull, sys.stderr.fileno())
    os.close(devnull)
    try:
        yield
    finally:
        os.dup2(old_stderr, sys.stderr.fileno())
        os.close(old_stderr)


def clear_console() -> None:
    os.system("cls" if os.name == "nt" else "clear")


# ---------------------------------------------------------------------------
# Media Processing Utility
# ---------------------------------------------------------------------------
class MediaServer:
    _tmp_media_dir = "/python/_tmp_media_dir"

    @staticmethod
    def process_incomming_wav(audio_payload, sample_rate: int) -> str:
        raw_bytes = audio_payload["bytes"]
        dtype = audio_payload["dtype"]
        shape = audio_payload["shape"]
        if isinstance(raw_bytes, dict) or not isinstance(raw_bytes, (bytes, bytearray)):
            import serpent
            raw_bytes = serpent.tobytes(raw_bytes)

        audio_array = numpy.frombuffer(raw_bytes, dtype=dtype).reshape(shape)
        return MediaServer.save_wav(audio_array, sample_rate)

    @staticmethod
    def save_wav(audio_array: numpy.ndarray, sample_rate: int) -> str:
        if audio_array.ndim > 1:
            audio_array = audio_array.T
        Path(MediaServer._tmp_media_dir).mkdir(parents=True, exist_ok=True)
        seed_string = str((time.time() * random.randint(1, 10))).replace(".", "-")
        output_filename = f"{MediaServer._tmp_media_dir}/user_input-{seed_string}.wav"
        soundfile.write(output_filename, audio_array, sample_rate)
        return output_filename


# ---------------------------------------------------------------------------
# Core RPC Service (Anthropic Claude + Google TTS Streaming Gateway)
# ---------------------------------------------------------------------------
@Pyro5.api.expose
class ClaudeServer:
    _PIL_TO_MEDIA_TYPE = {
        "JPEG": "image/jpeg",
        "PNG": "image/png",
        "GIF": "image/gif",
        "WEBP": "image/webp",
    }

    @staticmethod
    def system_instruction(instructions) -> list[dict]:
        instructions = json.dumps(instructions, indent=2) if isinstance(instructions, dict) else instructions
        return [{"role": "developer", "content": instructions}]

    @staticmethod
    def user_message(prompt: str) -> dict:
        return {"role": "user", "content": prompt}

    @staticmethod
    def basic_message(instructions: str, prompt: str) -> list[dict]:
        return [
            {"role": "developer", "content": instructions},
            {"role": "user", "content": prompt},
        ]

    @staticmethod
    def get_text_content(response: dict) -> str:
        return str(response["choices"][0]["message"]["content"]).strip()

    @staticmethod
    def list_available_voices() -> dict[str, str]:
        return dict(GOOGLE_TTS_VOICES)

    @staticmethod
    def _extract_text(response) -> str:
        """Extracts text blocks from a Claude Message, skipping thinking blocks."""
        parts = [
            block.text
            for block in getattr(response, "content", [])
            if getattr(block, "type", None) == "text"
        ]
        return "".join(parts)

    @staticmethod
    def _unwrap_bytes(payload) -> bytes:
        """Normalizes Pyro5/Serpent-serialized or base64-wrapped byte payloads."""
        if isinstance(payload, dict):
            if "data" in payload:
                return (
                    base64.b64decode(payload["data"])
                    if isinstance(payload["data"], str)
                    else bytes(payload["data"])
                )
            import serpent
            return serpent.tobytes(payload)
        return bytes(payload)

    @classmethod
    def _build_image_block(cls, raw_bytes: bytes, force_media_type: str | None = None) -> dict:
        """Converts raw image bytes into a Claude base64 image content block."""
        if force_media_type:
            media_type = force_media_type
            encoded_bytes = raw_bytes
        else:
            img = Image.open(BytesIO(raw_bytes))
            fmt = (img.format or "").upper()
            if fmt in cls._PIL_TO_MEDIA_TYPE:
                media_type = cls._PIL_TO_MEDIA_TYPE[fmt]
                encoded_bytes = raw_bytes
            else:
                buf = BytesIO()
                img.convert("RGB").save(buf, format="PNG")
                media_type = "image/png"
                encoded_bytes = buf.getvalue()

        return {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": media_type,
                "data": base64.standard_b64encode(encoded_bytes).decode("ascii"),
            },
        }

    @staticmethod
    def _extract_sample_rate(mime_type: str | None, default_rate: int = 24000) -> int:
        if mime_type:
            match = _SAMPLE_RATE_RE.search(mime_type)
            if match:
                return int(match.group(1))
        return default_rate

    @staticmethod
    def _strip_wav_header_if_present(audio_bytes: bytes) -> bytes:
        if len(audio_bytes) > 44 and audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
            return audio_bytes[44:]
        return audio_bytes

    def __init__(
        self,
        voice: str,
        model_name: str = "claude-sonnet-5-5",
        api_key: str | None = None,
        tts_api_key: str | None = None,
        tts_model: str = "gemini-3.8-flash-lite-tts",
        base_url: str | None = None,
        max_tokens: int = 4096,
        timeout: float = 600.0,
        max_retries: int = 2,
        workspace_id: str | None = None,
        verbose: bool = False,
    ):
        self.voice = resolve_voice(voice)
        self.model_name = model_name
        self.tts_model = tts_model
        self.max_tokens = int(max_tokens)
        self.verbose = verbose
        self.media = MediaServer()
        self.inference_lock = threading.Lock()

        resolved_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not resolved_key and not base_url:
            print("[WARN] ANTHROPIC_API_KEY not found in environment or --api-key!", file=sys.stderr)

        self.tts_api_key = (
            tts_api_key
            or os.environ.get("GOOGLE_TTS_API_KEY")
            or os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
        )
        if not self.tts_api_key:
            print(
                "[WARN] Google TTS API key not found (-tts-api-key / GOOGLE_TTS_API_KEY / GEMINI_API_KEY).",
                file=sys.stderr,
            )

        self._client_kwargs: dict = {
            "api_key": resolved_key,
            "timeout": float(timeout),
            "max_retries": int(max_retries),
        }
        if base_url:
            self._client_kwargs["base_url"] = base_url
        if workspace_id:
            self._client_kwargs["default_headers"] = {"anthropic-workspace-id": workspace_id}

        self.client = anthropic.Anthropic(**self._client_kwargs)

        endpoint = base_url or "https://api.anthropic.com"
        print(
            f"[SET-UP] ClaudeServer ready. Model: '{self.model_name}' "
            f"| TTS: '{self.tts_model}' (voice='{self.voice}') "
            f"| Endpoint: {endpoint} | RPC: Pyro5"
        )

    def _format_messages_for_claude(self, messages) -> tuple[str | None, list[dict]]:
        """Converts OpenAI-formatted messages into Claude's top-level system + messages list."""
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except Exception:
                messages = [{"role": "user", "content": messages}]

        system_parts: list[str] = []
        formatted: list[dict] = []

        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")

            if role in ("system", "developer"):
                if isinstance(content, list):
                    text_parts = [
                        p.get("text", "")
                        for p in content
                        if isinstance(p, dict) and p.get("type") == "text"
                    ]
                    system_parts.append(" ".join(text_parts))
                else:
                    system_parts.append(str(content))
                continue

            claude_role = "assistant" if role == "assistant" else "user"

            if isinstance(content, list):
                blocks = []
                for part in content:
                    if not isinstance(part, dict):
                        blocks.append({"type": "text", "text": str(part)})
                        continue
                    ptype = part.get("type")
                    if ptype == "text":
                        blocks.append({"type": "text", "text": part.get("text", "")})
                    elif ptype == "image":
                        blocks.append(part)
                    elif ptype == "image_url":
                        url = part.get("image_url", {}).get("url", "")
                        if url.startswith("data:") and ";base64," in url:
                            header, b64_data = url.split(";base64,", 1)
                            media_type = header.replace("data:", "", 1)
                            blocks.append(
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": media_type,
                                        "data": b64_data,
                                    },
                                }
                            )
                        elif url:
                            blocks.append({"type": "image", "source": {"type": "url", "url": url}})
                claude_content = blocks if blocks else [{"type": "text", "text": ""}]
            else:
                claude_content = [{"type": "text", "text": str(content)}]

            # Merge consecutive turns with the same role (required by Claude Messages API)
            if formatted and formatted[-1]["role"] == claude_role:
                formatted[-1]["content"].extend(claude_content)
            else:
                formatted.append({"role": claude_role, "content": claude_content})

        # Ensure conversation starts with a user turn
        if not formatted:
            formatted.append({"role": "user", "content": [{"type": "text", "text": "Hello"}]})
        elif formatted[0]["role"] != "user":
            formatted.insert(0, {"role": "user", "content": [{"type": "text", "text": "Continue."}]})

        # Claude 4.6+ / 5.x models reject trailing assistant prefills with 400
        if formatted[-1]["role"] == "assistant":
            formatted.append({"role": "user", "content": [{"type": "text", "text": "Continue."}]})

        system_prompt = "\n\n".join(p for p in system_parts if p.strip()) or None
        return system_prompt, formatted

    def _build_request_kwargs(
        self,
        system_prompt: str | None,
        claude_messages: list[dict],
        max_new_tokens: int | None,
    ) -> dict:
        kwargs: dict = {
            "model": self.model_name,
            "max_tokens": int(max_new_tokens or self.max_tokens),
            "messages": claude_messages,
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        return kwargs

    @staticmethod
    def _wrap_openai_response(text_output: str, stop_reason: str | None = "end_turn") -> dict:
        """Preserves OpenAI/llama_cpp dictionary structure for downstream Pyro5 clients."""
        return {
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": text_output,
                    },
                    "finish_reason": "stop" if stop_reason in (None, "end_turn") else stop_reason,
                }
            ]
        }

    def inference(self, messages, max_new_tokens: int | None = None, debug: bool | None = None) -> str:
        res = self.inference_and_get_response_object(messages, max_new_tokens=max_new_tokens, debug=debug)
        return str(res["choices"][0]["message"]["content"]).strip()

    def inference_and_get_response_object(
        self,
        messages,
        max_new_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        debug: bool | None = None,
    ) -> dict:
        is_debug = self.verbose if debug is None else debug
        if is_debug and (temperature is not None or top_p is not None):
            print("[WARN] temperature/top_p are ignored by Claude API version 2026-10-21.")

        try:
            system_prompt, claude_messages = self._format_messages_for_claude(messages)
            req_kwargs = self._build_request_kwargs(system_prompt, claude_messages, max_new_tokens)

            t_start = time.time()
            with self.inference_lock:
                response = self.client.messages.create(**req_kwargs)

            text_output = self._extract_text(response)

            if is_debug:
                printTotalRuntime(t_start, "Claude API inference")

            return self._wrap_openai_response(text_output, getattr(response, "stop_reason", None))
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Claude API inference failed: {e}") from e

    def stream_inference(
        self,
        messages,
        max_new_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        debug: bool | None = None,
    ) -> Generator[str, None, None]:
        is_debug = self.verbose if debug is None else debug
        if is_debug and (temperature is not None or top_p is not None):
            print("[WARN] temperature/top_p are ignored by Claude API version 2026-10-21.")

        try:
            system_prompt, claude_messages = self._format_messages_for_claude(messages)
            req_kwargs = self._build_request_kwargs(system_prompt, claude_messages, max_new_tokens)

            with self.inference_lock:
                with self.client.messages.stream(**req_kwargs) as stream:
                    for text in stream.text_stream:
                        if text:
                            yield text
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Claude API stream_inference failed: {e}") from e

    async def _async_stream_inference_tts(
        self,
        req_kwargs: dict,
        voice_name: str,
        debug: bool = False,
    ) -> str:
        """3-stage async pipeline: Claude text stream -> Google TTS audio stream -> local speakers."""
        if not self.tts_api_key:
            raise RuntimeError(
                "Google TTS API key is required for stream_inference_tts(). "
                "Provide -tts-api-key or set GOOGLE_TTS_API_KEY / GEMINI_API_KEY."
            )

        t_start = time.time()
        full_chunks: list[str] = []
        phrase_queue: asyncio.Queue[str | None] = asyncio.Queue()
        audio_queue: asyncio.Queue[tuple[bytes, int] | None] = asyncio.Queue(maxsize=64)

        tts_config = genai_types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=genai_types.SpeechConfig(
                voice_config=genai_types.VoiceConfig(
                    prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(
                        voice_name=voice_name,
                    )
                )
            ),
        )

        async def claude_producer() -> None:
            buffer = ""
            sent_first_phrase = False
            try:
                async with anthropic.AsyncAnthropic(**self._client_kwargs) as async_claude:
                    async with async_claude.messages.stream(**req_kwargs) as stream:
                        async for token in stream.text_stream:
                            if not token:
                                continue
                            full_chunks.append(token)
                            buffer += token

                            # Flush complete sentences immediately so TTS begins mid-generation
                            parts = _SENTENCE_SPLIT_RE.split(buffer)
                            if len(parts) > 1:
                                for ready in parts[:-1]:
                                    cleaned = ready.strip()
                                    if cleaned:
                                        await phrase_queue.put(cleaned)
                                        sent_first_phrase = True
                                buffer = parts[-1]
                            elif not sent_first_phrase and len(buffer) >= 120:
                                # Flush on an early clause boundary for fast time-to-first-audio
                                clause_parts = _CLAUSE_SPLIT_RE.split(buffer, maxsplit=1)
                                if len(clause_parts) == 2 and clause_parts[0].strip():
                                    await phrase_queue.put(clause_parts[0].strip())
                                    buffer = clause_parts[1]
                                    sent_first_phrase = True

                if buffer.strip():
                    await phrase_queue.put(buffer.strip())
            finally:
                await phrase_queue.put(None)

        async def google_tts_synthesizer() -> None:
            try:
                async with genai.Client(api_key=self.tts_api_key).aio as aclient:
                    while True:
                        phrase = await phrase_queue.get()
                        if phrase is None:
                            break

                        response_stream = await aclient.models.generate_content_stream(
                            model=self.tts_model,
                            contents=phrase,
                            config=tts_config,
                        )
                        first_chunk_of_phrase = True
                        async for chunk in response_stream:
                            parts = getattr(chunk, "parts", None)
                            if not parts and getattr(chunk, "candidates", None):
                                content = getattr(chunk.candidates[0], "content", None)
                                parts = getattr(content, "parts", None) if content else None
                            if not parts:
                                continue

                            for part in parts:
                                inline = getattr(part, "inline_data", None)
                                if not inline or not inline.data:
                                    continue

                                raw_audio = (
                                    base64.b64decode(inline.data)
                                    if isinstance(inline.data, str)
                                    else bytes(inline.data)
                                )
                                if first_chunk_of_phrase:
                                    raw_audio = self._strip_wav_header_if_present(raw_audio)
                                    first_chunk_of_phrase = False

                                if raw_audio:
                                    sample_rate = self._extract_sample_rate(
                                        getattr(inline, "mime_type", None), default_rate=24000
                                    )
                                    await audio_queue.put((raw_audio, sample_rate))
            finally:
                await audio_queue.put(None)

        async def local_speaker_player() -> None:
            loop = asyncio.get_running_loop()
            out_stream: sounddevice.RawOutputStream | None = None
            active_rate: int | None = None
            leftover = b""

            try:
                while True:
                    item = await audio_queue.get()
                    if item is None:
                        break

                    pcm_bytes, sample_rate = item
                    if leftover:
                        pcm_bytes = leftover + pcm_bytes
                        leftover = b""

                    # Keep 16-bit (2-byte) PCM frame alignment intact
                    if len(pcm_bytes) % 2 != 0:
                        leftover = pcm_bytes[-1:]
                        pcm_bytes = pcm_bytes[:-1]
                    if not pcm_bytes:
                        continue

                    if out_stream is None or active_rate != sample_rate:
                        if out_stream is not None:
                            await loop.run_in_executor(None, out_stream.stop)
                            await loop.run_in_executor(None, out_stream.close)
                        out_stream = sounddevice.RawOutputStream(
                            samplerate=sample_rate,
                            channels=1,
                            dtype="int16",
                        )
                        out_stream.start()
                        active_rate = sample_rate
                        if debug:
                            printTotalRuntime(t_start, f"TTS time-to-first-audio ({sample_rate} Hz)")

                    await loop.run_in_executor(None, out_stream.write, pcm_bytes)
            finally:
                if out_stream is not None:
                    await loop.run_in_executor(None, out_stream.stop)
                    await loop.run_in_executor(None, out_stream.close)

        await asyncio.gather(
            claude_producer(),
            google_tts_synthesizer(),
            local_speaker_player(),
        )

        if debug:
            printTotalRuntime(t_start, f"Claude + Google TTS ({voice_name})")

        return "".join(full_chunks).strip()

    def stream_inference_tts(
        self,
        messages,
        max_new_tokens: int | None = None,
        voice: str | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        debug: bool | None = None,
    ) -> str:
        """Streams Claude text asynchronously through Google TTS to local default speakers,
        returning the complete joined text response."""
        is_debug = self.verbose if debug is None else debug
        if is_debug and (temperature is not None or top_p is not None):
            print("[WARN] temperature/top_p are ignored by Claude API version 2026-10-21.")

        active_voice = resolve_voice(voice) if voice else self.voice

        try:
            system_prompt, claude_messages = self._format_messages_for_claude(messages)
            req_kwargs = self._build_request_kwargs(system_prompt, claude_messages, max_new_tokens)

            with self.inference_lock:
                return asyncio.run(
                    self._async_stream_inference_tts(
                        req_kwargs=req_kwargs,
                        voice_name=active_voice,
                        debug=is_debug,
                    )
                )
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Claude + Google TTS stream_inference_tts failed: {e}") from e

    def image_inference(self, prompt: str, image_bytes: bytes, max_new_tokens: int | None = None) -> dict:
        try:
            actual_bytes = self._unwrap_bytes(image_bytes)
            image_block = self._build_image_block(actual_bytes)
            req_kwargs = self._build_request_kwargs(
                system_prompt=None,
                claude_messages=[
                    {
                        "role": "user",
                        "content": [
                            image_block,
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
                max_new_tokens=max_new_tokens,
            )

            with self.inference_lock:
                response = self.client.messages.create(**req_kwargs)

            return self._wrap_openai_response(
                self._extract_text(response), getattr(response, "stop_reason", None)
            )
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Claude API image_inference failed: {e}") from e

    def video_inference(
        self,
        prompt: str,
        motion_jpeg: bytes | None = None,
        max_frames: int = 15,
        max_new_tokens: int | None = None,
    ) -> dict:
        t_start = time.time()
        if isinstance(prompt, (bytes, bytearray, dict)) and (motion_jpeg is None or isinstance(motion_jpeg, str)):
            prompt, motion_jpeg = str(motion_jpeg), prompt

        raw_mjpeg = self._unwrap_bytes(motion_jpeg)
        raw_splits = raw_mjpeg.split(b"\xff\xd8")
        frames = [b"\xff\xd8" + part for idx, part in enumerate(raw_splits) if idx > 0 and len(part) > 0]
        if not frames:
            raise ValueError("No valid JPEG frames found in motion_jpeg buffer.")

        total_frames = len(frames)
        if total_frames > max_frames:
            step = total_frames / max_frames
            sampled_frames = [frames[int(i * step)] for i in range(max_frames)]
        else:
            sampled_frames = frames

        content_blocks = [
            self._build_image_block(frame, force_media_type="image/jpeg") for frame in sampled_frames
        ]
        content_blocks.append({"type": "text", "text": prompt})

        req_kwargs = self._build_request_kwargs(
            system_prompt=None,
            claude_messages=[{"role": "user", "content": content_blocks}],
            max_new_tokens=max_new_tokens,
        )

        with self.inference_lock:
            response = self.client.messages.create(**req_kwargs)

        if self.verbose:
            printTotalRuntime(t_start, f"Claude video_inference ({len(sampled_frames)} frames)")

        return self._wrap_openai_response(
            self._extract_text(response), getattr(response, "stop_reason", None)
        )

    def audio_inference(
        self,
        prompt: str,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype,
        source_numpy_ndarray_shape,
        temperature: float | None = None,
    ):
        raise NotImplementedError(
            "The Anthropic Claude Messages API does not accept raw audio payloads natively. "
            "Transcribe the audio buffer locally (e.g., via RealtimeSTT / Whisper) first, "
            "then call inference() or stream_inference() with the transcript."
        )

    def audio_input_inference(
        self,
        messages,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype,
        source_numpy_ndarray_shape,
        return_full_response: bool = False,
    ):
        raise NotImplementedError(
            "The Anthropic Claude Messages API does not accept raw audio payloads natively. "
            "Transcribe the audio buffer locally first and append the text to messages before "
            "calling inference()."
        )

    def close(self) -> None:
        self.client.close()


# ---------------------------------------------------------------------------
# CLI Argument Parsing
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Anthropic Claude Pyro5 Gateway Server with Async Google TTS",
        allow_abbrev=False,
    )

    # Claude API parameters
    parser.add_argument(
        "-k", "--api-key",
        type=str,
        default=None,
        help="Anthropic API key (defaults to ANTHROPIC_API_KEY environment variable)",
    )
    parser.add_argument(
        "-m", "--model",
        type=str,
        default="claude-sonnet-5-5",
        help="Claude model ID (default: claude-sonnet-5-5)",
    )
    parser.add_argument(
        "-mxt", "--max-tokens", "--max_new_tokens",
        dest="max_tokens",
        type=int,
        default=4096,
        help="Max output tokens (default: 4096; includes adaptive thinking tokens on Claude 5.x)",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Override Anthropic API base URL (e.g., proxies or local Anthropic-compatible servers)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="HTTP request timeout in seconds (default: 600.0)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=2,
        help="Maximum SDK retries for transient errors (default: 2)",
    )
    parser.add_argument(
        "--workspace-id",
        type=str,
        default=None,
        help="Optional anthropic-workspace-id header for multi-workspace credentials",
    )
    parser.add_argument(
        "--instruction-path",
        type=str,
        default=None,
        help="Optional path to a system instruction file used for the startup handshake test",
    )

    # Google TTS parameters
    parser.add_argument(
        "-tts-api-key", "--tts-api-key",
        dest="tts_api_key",
        type=str,
        default=None,
        help="Google API key for Gemini TTS (falls back to GOOGLE_TTS_API_KEY / GEMINI_API_KEY / GOOGLE_API_KEY)",
    )
    parser.add_argument(
        "-voice", "--voice",
        dest="voice",
        type=str,
        default=None,
        help="Required Google TTS voice name (e.g. Zephyr). Omit to print all available voices.",
    )
    parser.add_argument(
        "--tts-model",
        type=str,
        default="gemini-3.8-flash-lite-tts",
        help="Google Gemini TTS model ID (default: gemini-3.8-flash-lite-tts; also gemini-3.8-flash-tts)",
    )

    # Pyro5 Daemon parameters
    parser.add_argument(
        "--host",
        type=str,
        default="0.0.0.0",
        help="Pyro5 bind host (default: 0.0.0.0)",
    )
    parser.add_argument(
        "-p", "--port",
        type=int,
        default=9090,
        help="Pyro5 daemon port (default: 9090)",
    )
    parser.add_argument(
        "-n", "--server-name",
        type=str,
        default="claude.server",
        help="Pyro5 registered objectId (default: claude.server)",
    )
    parser.add_argument(
        "-d", "--verbose",
        action="store_true",
        help="Enable verbose diagnostics",
    )

    args = parser.parse_args()

    # Enforce required -voice with zero defaults; print full list if missing or invalid
    if not args.voice:
        print("Error: -voice is required (no default voice is set).\n", file=sys.stderr)
        print(format_available_voices(), file=sys.stderr)
        sys.exit(2)

    try:
        args.voice = resolve_voice(args.voice)
    except ValueError as err:
        print(f"Error: {err}\n", file=sys.stderr)
        print(format_available_voices(), file=sys.stderr)
        sys.exit(2)

    return args

'''
pip install anthropic google-genai sounddevice Pyro5 Pillow numpy soundfile serpent
# On Fedora, ensure PortAudio is installed for sounddevice:
sudo dnf install portaudio

# List all 30 voices (no -voice provided):
python3 claude-api-client.py

# Run with Zephyr:
python3 claude-api-client.py \
  --api-key "$ANTHROPIC_API_KEY" \
  -tts-api-key "$GEMINI_API_KEY" \
  -voice zephyr \
  --port 9090 \
  --server-name claude.server
'''
# ---------------------------------------------------------------------------
# Daemon Entry Point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    try:
        args = parse_args()
    except SystemExit:
        raise
    except Exception as e:
        print(f"error parsing arguments: {e}", file=sys.stderr)
        sys.exit(1)

    clear_console()

    model = ClaudeServer(
        voice=args.voice,
        model_name=args.model,
        api_key=args.api_key,
        tts_api_key=args.tts_api_key,
        tts_model=args.tts_model,
        base_url=args.base_url,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
        max_retries=args.max_retries,
        workspace_id=args.workspace_id,
        verbose=args.verbose,
    )

    # Optional initial gateway handshake verification (speaks + prints response)
    if args.instruction_path and Path(args.instruction_path).exists():
        system_instructions = Path(args.instruction_path).read_text().strip()
        system_instructions = system_instructions.replace("@_max_new_tokens", str(args.max_tokens))
        init_prompts = ["State your designation, the current time and date please."]

        for init_prompt in init_prompts:
            payload = ClaudeServer.basic_message(system_instructions, init_prompt)
            print(f'user: "{init_prompt}"')

            _inference_time = time.time()
            reply = model.stream_inference_tts(payload, max_new_tokens=args.max_tokens)
            print(reply)
            printTotalRuntime(_inference_time, "[INIT HANDSHAKE]")

    daemon = Pyro5.api.Daemon(host=args.host, port=args.port)
    daemon_uri = (
        str(daemon.register(obj_or_class=model, objectId=args.server_name))
        .lower()
        .replace("0.0.0.0", socket.gethostname())
    )

    print(f"\n[DAEMON READY] Startup complete [{getTotalRuntime(_init_time)}]: {daemon_uri}")
    print(f"[DAEMON READY] Kill command: kill -9 {os.getpid()}\n")

    try:
        daemon.requestLoop()
    finally:
        model.close()

    os._exit(0)