#!/python/.venv/bin/python
"""
Hardware-agnostic Google Cloud AI wrapper (Gemini / Gemma / Argon / AI Studio / Vertex Express).
Preserves 100% of Gemma4Server's Pyro5 endpoints, method signatures, and return structures.

Default host environment variables (/etc/profile.d/ajmobile_env.sh):
    export GOOGLE_SERVICES_SPI_KEY="AIzaSy..."
    export AI_STUDIO_API_KEY="AQ.Ab8RN6..."
    export GEMINI_API_KEY="AQ.Ab8RN6..."
    export GEMINI_PRO_API_KEY="AQ.Ab8RN6..."
"""

import argparse
import atexit
import base64
import contextlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import faulthandler
import hashlib
import importlib.util
import inspect
from io import BytesIO
import json
import os
from pathlib import Path
import random
import re
import signal
import struct
import sys
import threading
import time
import traceback
from typing import Any, Callable, Generator, Iterable, Optional, get_type_hints
import urllib.error
import urllib.parse
import urllib.request

try:
    from _shell import mkdir
except ImportError:
    def mkdir(path: str):
        Path(path).mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# ENVIRONMENT VARIABLE LOADER (/etc/profile.d/ajmobile_env.sh)
# ---------------------------------------------------------------------------
ENV_PROFILE_PATH = "/etc/profile.d/ajmobile_env.sh"


def _load_host_env_profile(profile_path: str = ENV_PROFILE_PATH) -> None:
    """Ensures keys defined in /etc/profile.d/ajmobile_env.sh are loaded even in non-interactive shells."""
    try:
        p = Path(profile_path)
        if not p.is_file():
            return
        export_re = re.compile(r'^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$')
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line_stripped = line.strip()
            if not line_stripped or line_stripped.startswith("#"):
                continue
            m = export_re.match(line_stripped)
            if m:
                key, val = m.group(1), m.group(2).strip()
                if (val.startswith('"') and val.endswith('"')) or (
                    val.startswith("'") and val.endswith("'")
                ):
                    val = val[1:-1]
                os.environ.setdefault(key, val)
    except Exception:
        pass


_load_host_env_profile()


def _resolve_default_api_key(explicit_key: Optional[str] = None) -> str:
    """
    Resolves an API key from:
    1. An explicit key string or environment variable name (e.g. -k AI_STUDIO_API_KEY)
    2. Host environment variables in priority order (AI_STUDIO_API_KEY is default).
    """
    if explicit_key:
        explicit_key = explicit_key.strip()
        if explicit_key in os.environ and os.environ[explicit_key].strip():
            return os.environ[explicit_key].strip()
        return explicit_key

    for env_name in (
        "AI_STUDIO_API_KEY",
        "GOOGLE_SERVICES_SPI_KEY",
        "GEMINI_API_KEY",
        "GEMINI_PRO_API_KEY",
        "GOOGLE_API_KEY",
    ):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    return ""


def _get_all_candidate_api_keys(primary_key: Optional[str] = None) -> list[str]:
    """Returns a deduplicated list of available API keys for automatic auth failover."""
    keys: list[str] = []
    resolved_primary = _resolve_default_api_key(primary_key)
    if resolved_primary:
        keys.append(resolved_primary)

    for env_name in (
        "AI_STUDIO_API_KEY",
        "GOOGLE_SERVICES_SPI_KEY",
        "GEMINI_API_KEY",
        "GEMINI_PRO_API_KEY",
        "GOOGLE_API_KEY",
    ):
        val = os.environ.get(env_name, "").strip()
        if val and val not in keys:
            keys.append(val)
    return keys


# ---------------------------------------------------------------------------
# CLI ARGUMENT PARSING (Supports -m/--model, -k/--api_key, and legacy flags)
# ---------------------------------------------------------------------------
def _parse_cli_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Google Cloud AI Service Wrapper (Gemma / Gemini / Argon)"
    )
    default_key = _resolve_default_api_key()
    default_model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

    parser.add_argument(
        "-m",
        "--model",
        type=str,
        default=default_model,
        required=False,
        help="Google Cloud model_id/name (e.g. gemini-2.5-flash, gemini-2.5-pro, gemma-3-27b-it)",
    )
    parser.add_argument(
        "-k",
        "--api_key",
        type=str,
        default=default_key,
        required=False,
        help="Google API key or env var name (defaults to host env keys)",
    )

    # Backward-compatible arguments referenced by dependent scripts/services
    parser.add_argument("--config_json_filepath", type=str, default=None)
    parser.add_argument("--override_ctx", type=int, default=0)
    parser.add_argument("--max_new_tokens", type=int, default=512)
    parser.add_argument("--verbose", action="store_true", default=False)
    parser.add_argument("--ai_function_lib", type=str, default="/python/ai_function_lib")
    parser.add_argument("--memory_mapped", action="store_true", default=False)
    parser.add_argument("--use_cache", action="store_true", default=True)
    parser.add_argument("--memory_lock", action="store_true", default=False)
    parser.add_argument("--flash_attn", action="store_true", default=True)

    try:
        parsed_args, _ = parser.parse_known_args()
        parsed_args.api_key = _resolve_default_api_key(parsed_args.api_key)
        return parsed_args
    except Exception as e:
        print(f"error parsing arguments: {e}", file=sys.stderr)
        sys.exit(1)


args = _parse_cli_args()

import colorama
import numpy
from PIL import Image
import Pyro5.api
import soundfile

# Optional Google SDK imports (gracefully supports google-genai, google-generativeai, or direct REST)
_HAS_GOOGLE_GENAI = False
_HAS_LEGACY_GENAI = False

try:
    from google import genai as google_genai
    from google.genai import types as genai_types
    _HAS_GOOGLE_GENAI = True
except ImportError:
    google_genai = None
    genai_types = None

if not _HAS_GOOGLE_GENAI:
    try:
        import google.generativeai as legacy_genai
        _HAS_LEGACY_GENAI = True
    except ImportError:
        legacy_genai = None

Pyro5.config.DETAILED_TRACEBACK = True
faulthandler.enable()

# Hardware-agnostic constants kept for module-level backward compatibility
LOGICAL_CORES_INT: int = os.cpu_count() or 4
PHYSICAL_CORES_INT: int = LOGICAL_CORES_INT
PHYSICAL_CORES_STR: str = str(PHYSICAL_CORES_INT)
MAX_N_CTX_SIZE: int = 128_000

_init_time = time.time()
_ACTIVE_SERVER_INSTANCE: Optional["Gemma4Server"] = None


def _cleanup_active_server():
    global _ACTIVE_SERVER_INSTANCE
    if _ACTIVE_SERVER_INSTANCE is not None:
        try:
            _ACTIVE_SERVER_INSTANCE.close()
        except Exception:
            pass


atexit.register(_cleanup_active_server)


def force_terminate_hook(exctype, value, tb):
    print("--- CRITICAL EXCEPTION: FORCING TERMINATION ---", file=sys.stderr)
    traceback.print_exception(exctype, value, tb)
    _cleanup_active_server()
    os._exit(1)


sys.excepthook = force_terminate_hook


def handle_exit(sig, frame):
    print(f"signal {sig} received. Terminating.")
    _cleanup_active_server()
    os._exit(0)


signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
if hasattr(signal, "SIGQUIT"):
    signal.signal(signal.SIGQUIT, handle_exit)


def getruntime_min_sec(start) -> tuple[int, int]:
    return divmod((time.time() - start), 60)


def getTotalRuntime(start, _message=None) -> str:
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message:
        return f"{_message} completed in {int(minutes)} minutes, {seconds:.2f} seconds"
    return f"{int(minutes)} minutes and {seconds:.2f} seconds"


def printTotalRuntime(start, _message=None):
    print(getTotalRuntime(start, _message))


def print_runtime(start, _message):
    runtime_str = (
        colorama.Style.BRIGHT
        + colorama.Fore.LIGHTGREEN_EX
        + f"completed in {getTotalRuntime(start)}"
        + colorama.Style.RESET_ALL
    )
    print(_message, runtime_str)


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


def clear_console():
    os.system("clear")


def llm_timestamp(text: str) -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')} {text}"


def unwrap_pyro_bytes(payload: Any) -> bytes:
    """Fast helper to unwrap Pyro5/Serpent base64 dictionaries into raw bytes in-memory."""
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    if isinstance(payload, dict):
        if "data" in payload:
            data = payload["data"]
            return base64.b64decode(data) if isinstance(data, str) else bytes(data)
        import serpent

        return serpent.tobytes(payload)
    import serpent

    return serpent.tobytes(payload)


def pcm16_wav_bytes_in_memory(audio_array: numpy.ndarray, sample_rate: int) -> bytes:
    """Zero-dependency, ultra-fast in-memory PCM_16 WAV encoder using Python struct."""
    arr = numpy.asarray(audio_array)
    if arr.ndim > 1 and arr.shape[0] < arr.shape[1]:
        arr = arr.T
    channels = 1 if arr.ndim == 1 else arr.shape[1]

    if numpy.issubdtype(arr.dtype, numpy.floating):
        arr = numpy.clip(arr, -1.0, 1.0)
        pcm16 = (arr * 32767.0).astype(numpy.int16)
    else:
        pcm16 = arr.astype(numpy.int16, copy=False)

    raw_pcm = pcm16.tobytes()
    data_size = len(raw_pcm)
    byte_rate = sample_rate * channels * 2
    block_align = channels * 2

    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        16,
        b"data",
        data_size,
    )
    return header + raw_pcm


@dataclass
class TokenBudgetConfig:
    """Dedicated token budgets per pane."""
    max_n_ctx: int = 128_000
    system_budget: int = 1_500
    context_bank_budget: int = 40_000
    vision_frame_budget: int = 4_000
    max_active_vision_frames: int = 3
    vision_ttl_seconds: float = 45.0
    estimated_tokens_per_image: int = 1024
    jinja_turn_overhead: int = 14
    safety_margin: int = 512


@dataclass
class ContextBankItem:
    """Represents a file or code snippet uploaded into the Context Bank ('M' key)."""
    filename: str
    content: str
    token_count: int
    added_at: float = field(default_factory=time.time)


class MediaServer:
    _tmp_media_dir = "/tmp/_tmp_media_dir"

    @staticmethod
    def process_incomming_wav(audio_payload, sample_rate) -> str:
        raw_bytes = unwrap_pyro_bytes(audio_payload["bytes"])
        dtype = audio_payload["dtype"]
        shape = audio_payload["shape"]
        audio_array = numpy.frombuffer(raw_bytes, dtype=dtype).reshape(shape)
        return MediaServer.save_wav(audio_array, sample_rate)

    @staticmethod
    def save_wav(audio_array: numpy.ndarray, sample_rate) -> str:
        if audio_array.ndim > 1:
            audio_array = audio_array.T
        Path(MediaServer._tmp_media_dir).mkdir(parents=True, exist_ok=True)
        seed_string: str = str((time.time() * random.randint(1, 10))).replace(".", "-")
        output_filename = f"{MediaServer._tmp_media_dir}/user_input-{seed_string}.wav"
        soundfile.write(output_filename, audio_array, sample_rate)
        return output_filename

    @staticmethod
    def get_num_channels(audio_array: numpy.ndarray) -> int:
        if audio_array.ndim == 1:
            return 1
        elif audio_array.ndim == 2:
            return min(audio_array.shape)
        raise ValueError(f"Unexpected audio array dimensions: {audio_array.ndim}")


# ===========================================================================
# HARDWARE-AGNOSTIC GOOGLE CLOUD API ADAPTER
# ===========================================================================
class GoogleCloudModelAdapter:
    """
    Drop-in cloud replacement for llama_cpp.Llama.
    Emulates .create_chat_completion(), .tokenize(), .n_ctx(), and .close()
    against Google's Cloud API (Gemini / Gemma / Argon / AI Studio / Vertex Express).
    """

    _TOKEN_SPLIT_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)

    def __init__(
        self,
        model_name: str,
        api_key: Optional[str] = None,
        n_ctx: int = MAX_N_CTX_SIZE,
        verbose: bool = False,
    ):
        self.model_name = self._normalize_model_id(model_name)
        self.candidate_keys = _get_all_candidate_api_keys(api_key)
        if not self.candidate_keys:
            raise ValueError(
                "No Google API key provided. Pass -k/--api_key or set GEMINI_PRO_API_KEY, "
                "GEMINI_API_KEY, AI_STUDIO_API_KEY, or GOOGLE_SERVICES_SPI_KEY."
            )
        self.api_key = self.candidate_keys[0]
        self._n_ctx = int(n_ctx) if n_ctx and n_ctx > 0 else MAX_N_CTX_SIZE
        self.verbose = verbose
        self._closed = False

    @staticmethod
    def _normalize_model_id(raw_model: Optional[str]) -> str:
        """Maps legacy local GGUF paths or model aliases to valid Google Cloud model IDs."""
        if not raw_model:
            return os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

        cleaned = raw_model.strip()
        if cleaned.endswith(".gguf") or "/" in cleaned:
            stem = Path(cleaned).stem.lower()
            if "gemma" in stem:
                if "27b" in stem or "31b" in stem or "26b" in stem:
                    return os.environ.get("GEMINI_MODEL", "gemma-3-27b-it")
                if "12b" in stem or "9b" in stem:
                    return os.environ.get("GEMINI_MODEL", "gemma-3-12b-it")
                if "4b" in stem or "2b" in stem:
                    return os.environ.get("GEMINI_MODEL", "gemma-3-4b-it")
            return os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

        if cleaned.startswith("models/"):
            cleaned = cleaned[len("models/"):]
        return cleaned

    def n_ctx(self) -> int:
        return self._n_ctx

    def tokenize(self, text_bytes: bytes, add_bos: bool = False) -> list[int]:
        """Fast, zero-latency local token estimator compatible with count_text_tokens()."""
        if isinstance(text_bytes, (bytes, bytearray)):
            text = text_bytes.decode("utf-8", errors="ignore")
        else:
            text = str(text_bytes)
        if not text:
            return [1] if add_bos else []

        pieces = self._TOKEN_SPLIT_RE.findall(text)
        approx_count = max(len(pieces), int(len(text) / 3.8))
        if add_bos:
            approx_count += 1
        return [1] * max(1, approx_count)

    def close(self) -> None:
        self._closed = True

    @staticmethod
    def _strip_markdown_json_fences(text: str) -> str:
        """Ensures structured JSON responses are clean even if the model wraps them in ```json fences."""
        cleaned = text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()
        return cleaned

    @classmethod
    def _sanitize_json_schema_for_google(cls, schema: Any) -> Any:
        """
        Recursively sanitizes JSON schemas for Google's API:
        - Ensures OBJECT types never have empty `properties: {}` (which triggers HTTP 400).
        - Strips unsupported keywords like `default` if present inside nested properties.
        """
        if not isinstance(schema, dict):
            return schema

        cleaned: dict[str, Any] = {}
        for k, v in schema.items():
            if k == "default":
                continue
            if k == "properties" and isinstance(v, dict):
                props = {pk: cls._sanitize_json_schema_for_google(pv) for pk, pv in v.items()}
                if not props:
                    props = {"_placeholder": {"type": "string"}}
                cleaned[k] = props
            elif k == "items" and isinstance(v, dict):
                cleaned[k] = cls._sanitize_json_schema_for_google(v)
            else:
                cleaned[k] = v

        if cleaned.get("type") == "object" and not cleaned.get("properties"):
            cleaned["properties"] = {"_placeholder": {"type": "string"}}
        return cleaned

    @staticmethod
    def _parse_data_uri(data_uri: str) -> tuple[str, bytes]:
        """Extracts (mime_type, raw_bytes) from a `data:<mime>;base64,<payload>` URL."""
        if not data_uri.startswith("data:") or "," not in data_uri:
            raise ValueError(f"Unsupported media URI format: {data_uri[:48]}...")
        header, b64_payload = data_uri.split(",", 1)
        mime_type = header[5:].split(";")[0].strip() or "application/octet-stream"
        return mime_type, base64.b64decode(b64_payload)

    def _convert_messages(
        self,
        messages: list[dict[str, Any]],
        response_format: Optional[dict[str, Any]] = None,
        fold_system_into_user: bool = False,
        fold_schema_into_prompt: bool = False,
    ) -> tuple[Optional[str], list[dict[str, Any]]]:
        """
        Converts OpenAI/Llama-cpp style messages (including multimodal image/video/audio data URIs)
        into normalized Google API system_instruction + alternating user/model turns.
        """
        system_chunks: list[str] = []
        raw_turns: list[dict[str, Any]] = []

        for msg in messages:
            role = str(msg.get("role", "user")).strip().lower()
            content = msg.get("content", "")

            if role in ("developer", "system"):
                if isinstance(content, str):
                    if content.strip():
                        system_chunks.append(content.strip())
                else:
                    system_chunks.append(json.dumps(content))
                continue

            google_role = "model" if role in ("assistant", "model") else "user"
            parts: list[dict[str, Any]] = []

            if isinstance(content, str):
                parts.append({"type": "text", "text": content})
            elif isinstance(content, list):
                for item in content:
                    if not isinstance(item, dict):
                        parts.append({"type": "text", "text": str(item)})
                        continue
                    p_type = item.get("type")
                    if p_type == "text":
                        txt = item.get("text", "")
                        if txt:
                            parts.append({"type": "text", "text": txt})
                    elif p_type == "image_url":
                        url = item.get("image_url", {}).get("url", "")
                        if url.startswith("data:"):
                            mime_type, raw_bytes = self._parse_data_uri(url)
                            parts.append(
                                {
                                    "type": "inline_data",
                                    "mime_type": mime_type,
                                    "data": raw_bytes,
                                }
                            )
                        elif url:
                            parts.append({"type": "text", "text": f"[Media URL: {url}]"})
            else:
                parts.append({"type": "text", "text": json.dumps(content, default=str)})

            if not parts:
                parts.append({"type": "text", "text": ""})

            # Merge consecutive turns of the same role to satisfy strict Google turn alternation
            if raw_turns and raw_turns[-1]["role"] == google_role:
                raw_turns[-1]["parts"].extend(parts)
            else:
                raw_turns.append({"role": google_role, "parts": parts})

        if not raw_turns:
            raw_turns.append({"role": "user", "parts": [{"type": "text", "text": "Hello."}]})

        # Ensure first turn is 'user'
        if raw_turns[0]["role"] != "user":
            raw_turns.insert(0, {"role": "user", "parts": [{"type": "text", "text": "Context:"}]})

        if response_format and response_format.get("type") == "json_object" and fold_schema_into_prompt:
            schema = response_format.get("schema")
            schema_instruction = (
                "IMPORTANT: Respond ONLY with a valid JSON object matching this exact JSON schema "
                "(do not include markdown code fences or extra commentary):\n"
                f"{json.dumps(schema)}"
                if schema
                else "IMPORTANT: Respond ONLY with a valid JSON object."
            )
            system_chunks.append(schema_instruction)

        system_instruction = "\n\n".join(system_chunks).strip() if system_chunks else None

        if fold_system_into_user and system_instruction:
            prefix_part = {
                "type": "text",
                "text": f"[SYSTEM INSTRUCTIONS]\n{system_instruction}\n[END SYSTEM INSTRUCTIONS]\n\n",
            }
            raw_turns[0]["parts"].insert(0, prefix_part)
            system_instruction = None

        return system_instruction, raw_turns

    @staticmethod
    def _filter_stop_sequences(stops: Optional[list[str]]) -> list[str]:
        """Google Gemini API allows at most 5 stop_sequences and handles turn tokens natively."""
        if not stops:
            return []
        filtered = [
            s for s in stops
            if s and s not in ("<start_of_turn>", "<end_of_turn>", "<end_of_turn|>", "<|turn|>")
        ]
        return filtered[:5]

    @staticmethod
    def _wrap_completion_response(text: str, model_name: str) -> dict[str, Any]:
        return {
            "id": f"chatcmpl-{int(time.time() * 1000)}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model_name,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": text,
                    },
                    "finish_reason": "stop",
                }
            ],
        }

    @staticmethod
    def _wrap_stream_chunk(delta_text: str, model_name: str) -> dict[str, Any]:
        return {
            "id": f"chatcmpl-stream-{int(time.time() * 1000)}",
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": model_name,
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "content": delta_text,
                    },
                    "finish_reason": None,
                }
            ],
        }

    # -----------------------------------------------------------------------
    # BACKEND 1: google-genai SDK (`from google import genai`)
    # -----------------------------------------------------------------------
    def _call_google_genai_sdk(
        self,
        api_key: str,
        use_vertex: bool,
        messages: list[dict[str, Any]],
        max_tokens: int,
        temperature: float,
        top_p: float,
        stop: Optional[list[str]],
        stream: bool,
        response_format: Optional[dict[str, Any]],
        compat_mode: bool = False,
    ):
        is_gemma = "gemma" in self.model_name.lower()
        fold_sys = compat_mode or is_gemma
        fold_schema = compat_mode or is_gemma

        system_instruction, turns = self._convert_messages(
            messages=messages,
            response_format=response_format,
            fold_system_into_user=fold_sys,
            fold_schema_into_prompt=fold_schema,
        )

        client_kwargs: dict[str, Any] = {"api_key": api_key}
        if use_vertex:
            client_kwargs["vertexai"] = True
        client = google_genai.Client(**client_kwargs)

        sdk_contents: list[Any] = []
        for turn in turns:
            sdk_parts: list[Any] = []
            for p in turn["parts"]:
                if p["type"] == "text":
                    sdk_parts.append(genai_types.Part.from_text(text=p["text"]))
                elif p["type"] == "inline_data":
                    sdk_parts.append(
                        genai_types.Part.from_bytes(
                            data=p["data"],
                            mime_type=p["mime_type"],
                        )
                    )
            sdk_contents.append(
                genai_types.Content(role=turn["role"], parts=sdk_parts)
            )

        cfg_kwargs: dict[str, Any] = {
            "max_output_tokens": int(max_tokens),
            "temperature": float(temperature),
            "top_p": float(top_p),
        }

        stops = self._filter_stop_sequences(stop)
        if stops and not compat_mode:
            cfg_kwargs["stop_sequences"] = stops

        if system_instruction and not fold_sys:
            cfg_kwargs["system_instruction"] = system_instruction

        is_json_mode = bool(response_format and response_format.get("type") == "json_object")
        if is_json_mode and not fold_schema:
            cfg_kwargs["response_mime_type"] = "application/json"
            raw_schema = response_format.get("schema")
            if raw_schema:
                cfg_kwargs["response_schema"] = self._sanitize_json_schema_for_google(raw_schema)

        config = genai_types.GenerateContentConfig(**cfg_kwargs)

        if not stream:
            resp = client.models.generate_content(
                model=self.model_name,
                contents=sdk_contents,
                config=config,
            )
            text = getattr(resp, "text", None) or ""
            if is_json_mode:
                text = self._strip_markdown_json_fences(text)
            return self._wrap_completion_response(text, self.model_name)

        def _stream_generator():
            resp_stream = client.models.generate_content_stream(
                model=self.model_name,
                contents=sdk_contents,
                config=config,
            )
            for chunk in resp_stream:
                chunk_text = getattr(chunk, "text", None)
                if chunk_text:
                    yield self._wrap_stream_chunk(chunk_text, self.model_name)

        return _stream_generator()

    # -----------------------------------------------------------------------
    # BACKEND 2: Direct REST / SSE Fallback (Zero external SDK dependency)
    # -----------------------------------------------------------------------
    def _build_rest_url(self, api_key: str, stream: bool, use_vertex: bool) -> str:
        action = "streamGenerateContent" if stream else "generateContent"
        encoded_key = urllib.parse.quote(api_key, safe="")
        if use_vertex:
            base = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{self.model_name}:{action}"
        else:
            base = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_name}:{action}"
        if stream:
            return f"{base}?alt=sse&key={encoded_key}"
        return f"{base}?key={encoded_key}"

    def _build_rest_payload(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int,
        temperature: float,
        top_p: float,
        stop: Optional[list[str]],
        response_format: Optional[dict[str, Any]],
        compat_mode: bool = False,
    ) -> dict[str, Any]:
        is_gemma = "gemma" in self.model_name.lower()
        fold_sys = compat_mode or is_gemma
        fold_schema = compat_mode or is_gemma

        system_instruction, turns = self._convert_messages(
            messages=messages,
            response_format=response_format,
            fold_system_into_user=fold_sys,
            fold_schema_into_prompt=fold_schema,
        )

        contents: list[dict[str, Any]] = []
        for turn in turns:
            rest_parts: list[dict[str, Any]] = []
            for p in turn["parts"]:
                if p["type"] == "text":
                    rest_parts.append({"text": p["text"]})
                elif p["type"] == "inline_data":
                    rest_parts.append(
                        {
                            "inlineData": {
                                "mimeType": p["mime_type"],
                                "data": base64.b64encode(p["data"]).decode("ascii"),
                            }
                        }
                    )
            contents.append({"role": turn["role"], "parts": rest_parts})

        gen_config: dict[str, Any] = {
            "maxOutputTokens": int(max_tokens),
            "temperature": float(temperature),
            "topP": float(top_p),
        }
        stops = self._filter_stop_sequences(stop)
        if stops and not compat_mode:
            gen_config["stopSequences"] = stops

        is_json_mode = bool(response_format and response_format.get("type") == "json_object")
        if is_json_mode and not fold_schema:
            gen_config["responseMimeType"] = "application/json"
            raw_schema = response_format.get("schema")
            if raw_schema:
                gen_config["responseSchema"] = self._sanitize_json_schema_for_google(raw_schema)

        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": gen_config,
        }
        if system_instruction and not fold_sys:
            body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        return body

    @staticmethod
    def _extract_text_from_rest_json(data: dict[str, Any]) -> str:
        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        return "".join(p.get("text", "") for p in parts if isinstance(p, dict))

    def _call_rest_api(
        self,
        api_key: str,
        use_vertex: bool,
        messages: list[dict[str, Any]],
        max_tokens: int,
        temperature: float,
        top_p: float,
        stop: Optional[list[str]],
        stream: bool,
        response_format: Optional[dict[str, Any]],
        compat_mode: bool = False,
    ):
        url = self._build_rest_url(api_key=api_key, stream=stream, use_vertex=use_vertex)
        payload = self._build_rest_payload(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            stop=stop,
            response_format=response_format,
            compat_mode=compat_mode,
        )
        req_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=req_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        is_json_mode = bool(response_format and response_format.get("type") == "json_object")

        if not stream:
            with urllib.request.urlopen(req, timeout=120) as resp:
                raw_body = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw_body)
                text = self._extract_text_from_rest_json(parsed)
                if is_json_mode:
                    text = self._strip_markdown_json_fences(text)
                return self._wrap_completion_response(text, self.model_name)

        def _sse_generator():
            with urllib.request.urlopen(req, timeout=120) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        chunk_obj = json.loads(data_str)
                        delta_text = self._extract_text_from_rest_json(chunk_obj)
                        if delta_text:
                            yield self._wrap_stream_chunk(delta_text, self.model_name)
                    except Exception:
                        continue

        return _sse_generator()

    # -----------------------------------------------------------------------
    # UNIFIED DISPATCHER WITH AUTOMATIC ENDPOINT & COMPATIBILITY FAILOVER
    # -----------------------------------------------------------------------
    def create_chat_completion(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int = 512,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stop: Optional[list[str]] = None,
        stream: bool = False,
        repeat_penalty: float = 1.0,
        frequency_penalty: float = 0.0,
        presence_penalty: float = 0.0,
        response_format: Optional[dict[str, Any]] = None,
        **kwargs,
    ):
        """
        Executes chat completion against Google Cloud API with automatic failover across:
        - Standard Developer API (AI Studio) and Vertex Express Mode (for `AQ.` keys)
        - Compatibility mode (for Gemma/custom models that reject system_instruction or response_schema)
        """
        last_error: Optional[Exception] = None

        # Build attempts across available keys and endpoint modes
        attempts: list[tuple[str, bool, bool]] = []
        for key in self.candidate_keys:
            is_aq_key = key.startswith("AQ.")
            if is_aq_key:
                attempts.append((key, False, False))
                attempts.append((key, True, False))
                attempts.append((key, False, True))
                attempts.append((key, True, True))
            else:
                attempts.append((key, False, False))
                attempts.append((key, False, True))

        for api_key, use_vertex, compat_mode in attempts:
            try:
                if _HAS_GOOGLE_GENAI:
                    return self._call_google_genai_sdk(
                        api_key=api_key,
                        use_vertex=use_vertex,
                        messages=messages,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        top_p=top_p,
                        stop=stop,
                        stream=stream,
                        response_format=response_format,
                        compat_mode=compat_mode,
                    )
                else:
                    return self._call_rest_api(
                        api_key=api_key,
                        use_vertex=use_vertex,
                        messages=messages,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        top_p=top_p,
                        stop=stop,
                        stream=stream,
                        response_format=response_format,
                        compat_mode=compat_mode,
                    )
            except Exception as err:
                last_error = err
                if self.verbose:
                    print(
                        f"[CLOUD ADAPTER RETRY] model={self.model_name} vertex={use_vertex} "
                        f"compat={compat_mode} -> {type(err).__name__}: {err}",
                        file=sys.stderr,
                    )
                continue

        raise RuntimeError(
            f"Google Cloud API call failed for model '{self.model_name}': {last_error}"
        ) from last_error


# ===========================================================================
# PYRO5 SERVER IMPLEMENTATION (100% SIGNATURE-COMPATIBLE)
# ===========================================================================
@Pyro5.api.expose
class Gemma4Server:
    TARGET_STOPS = [
        "User:",
        "<turn>",
        "</turn>",
        "<|turn|>",
        "<start_of_turn>",
        "<end_of_turn|>",
        "<end_of_turn>",
    ]

    _ABBREVIATIONS = {
        "mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.", "vs.",
        "etc.", "e.g.", "i.e.", "fig.", "inc.", "ltd.", "co.", "corp.",
        "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.", "sep.",
        "sept.", "oct.", "nov.", "dec.", "py.", "v."
    }

    _SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

    @staticmethod
    def system_instruction(instructions) -> list[dict]:
        instructions = (
            json.dumps(instructions, indent=2)
            if isinstance(instructions, dict)
            else instructions
        )
        return [{"role": "developer", "content": instructions}]

    @staticmethod
    def user_message(prompt) -> dict:
        return {"role": "user", "content": prompt}

    @staticmethod
    def basic_message(instructions, prompt) -> list[dict]:
        return [
            {"role": "developer", "content": instructions},
            {"role": "user", "content": prompt},
        ]

    @staticmethod
    def get_text_content(response):
        return str(response["choices"][0]["message"]["content"]).strip()

    def __init__(
        self,
        gguf_file: str = None,
        mmproj_file: str = None,
        verbose: bool = False,
        threads: int = PHYSICAL_CORES_INT,
        override_ctx: int = args.override_ctx,
        model_name: Optional[str] = None,
        api_key: Optional[str] = None,
    ):
        global _ACTIVE_SERVER_INSTANCE
        self.is_ready: bool = False
        self.gguf_file = gguf_file or args.model
        self.mmproj_file = mmproj_file
        self.media = MediaServer()
        self.verbose = verbose
        self.inference_lock = threading.RLock()
        self._model_closed = False

        # Resolve Cloud Model ID & API Key
        if model_name:
            resolved_model = model_name
        elif args.model and (not gguf_file or gguf_file.endswith(".gguf") or "/" in str(gguf_file)):
            resolved_model = args.model
        else:
            resolved_model = gguf_file or args.model

        self.model_name = GoogleCloudModelAdapter._normalize_model_id(resolved_model)
        self.api_key = _resolve_default_api_key(api_key or args.api_key)

        self.device = "google_cloud"
        self.threads = int(threads) if threads and int(threads) > 0 else PHYSICAL_CORES_INT
        self.batch_threads = LOGICAL_CORES_INT
        self.chat_handler = None

        target_n_ctx = MAX_N_CTX_SIZE
        if override_ctx and override_ctx > 0:
            target_n_ctx = min(int(override_ctx), MAX_N_CTX_SIZE)
        self.target_n_ctx = target_n_ctx

        print(
            f"[GOOGLE CLOUD AI SERVICE] Model: {self.model_name} | "
            f"Context Window: {self.target_n_ctx:,} | "
            f"SDK: {'google-genai' if _HAS_GOOGLE_GENAI else 'REST-HTTPS'}"
        )

        self.model = GoogleCloudModelAdapter(
            model_name=self.model_name,
            api_key=self.api_key,
            n_ctx=self.target_n_ctx,
            verbose=self.verbose,
        )
        # Share the same multimodal cloud adapter for projector_model references
        self.projector_model = self.model

        effective_budget_ctx = (
            min(target_n_ctx, 91_000) if override_ctx == 0 else target_n_ctx
        )
        scaled_bank_budget = min(40_000, max(4_096, int(effective_budget_ctx * 0.45)))
        self.budget = TokenBudgetConfig(
            max_n_ctx=effective_budget_ctx,
            context_bank_budget=scaled_bank_budget,
        )
        self._token_cache: dict[str, int] = {}
        self._context_bank: dict[str, ContextBankItem] = {}
        _ACTIVE_SERVER_INSTANCE = self
        self.is_ready: bool = True

    # =========================================================================
    # TOKEN MANAGEMENT, EPHEMERAL VISION PRUNER, & CONTEXT BANK ('M' & 'V' KEYS)
    # =========================================================================

    def configure_token_budget(
        self,
        max_n_ctx: Optional[int] = None,
        context_bank_budget: Optional[int] = None,
        vision_frame_budget: Optional[int] = None,
        max_active_vision_frames: Optional[int] = None,
        vision_ttl_seconds: Optional[float] = None,
        safety_margin: Optional[int] = None,
    ) -> dict[str, Any]:
        """Pyro5 endpoint to dynamically tune token budgets at runtime."""
        if max_n_ctx is not None and max_n_ctx > 0:
            self.budget.max_n_ctx = min(int(max_n_ctx), self.target_n_ctx)
        if context_bank_budget is not None and context_bank_budget >= 0:
            max_safe_bank = max(
                0,
                self.get_effective_n_ctx()
                - self.budget.system_budget
                - self.budget.safety_margin
                - 1024,
            )
            self.budget.context_bank_budget = min(int(context_bank_budget), max_safe_bank)
        if vision_frame_budget is not None and vision_frame_budget >= 0:
            self.budget.vision_frame_budget = int(vision_frame_budget)
        if max_active_vision_frames is not None and max_active_vision_frames >= 0:
            self.budget.max_active_vision_frames = int(max_active_vision_frames)
        if vision_ttl_seconds is not None and vision_ttl_seconds >= 0:
            self.budget.vision_ttl_seconds = float(vision_ttl_seconds)
        if safety_margin is not None and safety_margin >= 64:
            self.budget.safety_margin = int(safety_margin)

        return {
            "effective_n_ctx": self.get_effective_n_ctx(),
            "context_bank_budget": self.budget.context_bank_budget,
            "vision_frame_budget": self.budget.vision_frame_budget,
            "max_active_vision_frames": self.budget.max_active_vision_frames,
            "vision_ttl_seconds": self.budget.vision_ttl_seconds,
            "safety_margin": self.budget.safety_margin,
        }

    def get_effective_n_ctx(self) -> int:
        model_ctx = getattr(self, "target_n_ctx", MAX_N_CTX_SIZE)
        if hasattr(self, "model") and self.model is not None and hasattr(self.model, "n_ctx"):
            try:
                raw_ctx = int(self.model.n_ctx())
                if raw_ctx > 0:
                    model_ctx = raw_ctx
            except Exception:
                pass
        return min(model_ctx, self.budget.max_n_ctx)

    def count_text_tokens(self, text: str, add_bos: bool = False) -> int:
        if not text:
            return 0

        cache_key = hashlib.sha256(f"{int(add_bos)}:{text}".encode("utf-8")).hexdigest()
        cached = self._token_cache.get(cache_key)
        if cached is not None:
            return cached

        if hasattr(self, "model") and self.model is not None:
            tokens = self.model.tokenize(text.encode("utf-8"), add_bos=add_bos)
            count = len(tokens)
        else:
            count = max(1, len(text) // 4)

        if len(self._token_cache) > 4096:
            self._token_cache.clear()
        self._token_cache[cache_key] = count
        return count

    @staticmethod
    def _message_has_image(message: dict[str, Any]) -> bool:
        content = message.get("content")
        if not isinstance(content, list):
            return False
        return any(isinstance(p, dict) and p.get("type") == "image_url" for p in content)

    def count_message_tokens(self, message: dict[str, Any]) -> int:
        if "_cached_tokens" in message and not self._message_has_image(message):
            return int(message["_cached_tokens"])

        total = self.budget.jinja_turn_overhead
        content = message.get("content", "")

        if isinstance(content, str):
            total += self.count_text_tokens(content, add_bos=False)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                p_type = part.get("type")
                if p_type == "text":
                    total += self.count_text_tokens(part.get("text", ""), add_bos=False)
                elif p_type == "image_url":
                    total += self.budget.estimated_tokens_per_image
        else:
            total += self.count_text_tokens(json.dumps(content, default=str), add_bos=False)

        if not self._message_has_image(message):
            message["_cached_tokens"] = total
        return total

    # --- Context Bank ('M' key) Pyro5 Endpoints ---

    def add_to_context_bank(self, filename: str, content: str) -> dict[str, Any]:
        formatted = f"--- FILE: {filename} ---\n{content}\n--- END FILE: {filename} ---\n"
        file_tokens = self.count_text_tokens(formatted, add_bos=False)

        current_bank_tokens = sum(
            item.token_count for k, item in self._context_bank.items() if k != filename
        )

        if current_bank_tokens + file_tokens > self.budget.context_bank_budget:
            remaining = max(0, self.budget.context_bank_budget - current_bank_tokens)
            return {
                "accepted": False,
                "filename": filename,
                "file_tokens": file_tokens,
                "total_bank_tokens": current_bank_tokens,
                "budget": self.budget.context_bank_budget,
                "message": (
                    f"Rejected '{filename}' ({file_tokens:,} tokens): exceeds remaining "
                    f"Context Bank budget ({remaining:,} / {self.budget.context_bank_budget:,} tokens)."
                ),
            }

        self._context_bank[filename] = ContextBankItem(
            filename=filename,
            content=formatted,
            token_count=file_tokens,
        )
        new_total = current_bank_tokens + file_tokens
        return {
            "accepted": True,
            "filename": filename,
            "file_tokens": file_tokens,
            "total_bank_tokens": new_total,
            "budget": self.budget.context_bank_budget,
            "message": (
                f"Loaded '{filename}' ({file_tokens:,} tokens). "
                f"Context Bank: {new_total:,} / {self.budget.context_bank_budget:,} tokens."
            ),
        }

    def remove_from_context_bank(self, filename: str) -> bool:
        return self._context_bank.pop(filename, None) is not None

    def clear_context_bank(self) -> dict[str, Any]:
        self._context_bank.clear()
        return {"cleared": True, "total_bank_tokens": 0}

    def get_context_bank_status(self) -> dict[str, Any]:
        total = sum(item.token_count for item in self._context_bank.values())
        return {
            "files": {k: v.token_count for k, v in self._context_bank.items()},
            "total_bank_tokens": total,
            "budget": self.budget.context_bank_budget,
            "remaining_tokens": max(0, self.budget.context_bank_budget - total),
        }

    def _get_context_bank_block(self) -> tuple[str, int]:
        if not self._context_bank:
            return "", 0
        header = "[CONTEXT BANK - ACTIVE UPLOADED FILES]\n"
        body = "\n".join(item.content for item in self._context_bank.values())
        footer = "\n[END CONTEXT BANK]"
        full_text = f"{header}{body}{footer}"
        total_tokens = (
            sum(item.token_count for item in self._context_bank.values())
            + self.count_text_tokens(header + footer, add_bos=False)
        )
        return full_text, total_tokens

    # --- Ephemeral Vision Frame Pruner ('V' Key) ---

    def prune_ephemeral_vision_frames(
        self,
        messages: list[dict[str, Any]],
        now: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        if not messages:
            return []

        now = now or time.time()
        kept_historical_frames = 0
        used_vision_tokens = 0
        last_idx = len(messages) - 1
        pruned_messages: list[dict[str, Any]] = [None] * len(messages)  # type: ignore

        for idx in range(last_idx, -1, -1):
            msg = messages[idx]
            content = msg.get("content")

            if idx == last_idx or not isinstance(content, list) or not self._message_has_image(msg):
                pruned_messages[idx] = dict(msg)
                continue

            msg_ts = msg.get("_timestamp")
            is_expired = (
                self.budget.vision_ttl_seconds > 0
                and msg_ts is not None
                and (now - float(msg_ts)) > self.budget.vision_ttl_seconds
            )

            new_parts: list[dict[str, Any]] = []
            for part in reversed(content):
                if isinstance(part, dict) and part.get("type") == "image_url":
                    can_keep = (
                        not is_expired
                        and kept_historical_frames < self.budget.max_active_vision_frames
                        and (used_vision_tokens + self.budget.estimated_tokens_per_image)
                        <= self.budget.vision_frame_budget
                    )
                    if can_keep:
                        new_parts.append(part)
                        kept_historical_frames += 1
                        used_vision_tokens += self.budget.estimated_tokens_per_image
                else:
                    new_parts.append(part)

            new_parts.reverse()
            msg_copy = dict(msg)

            has_remaining_images = any(
                isinstance(p, dict) and p.get("type") == "image_url" for p in new_parts
            )
            if not has_remaining_images:
                text_fragments = [
                    p.get("text", "")
                    for p in new_parts
                    if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
                ]
                collapsed_text = "\n".join(text_fragments).strip()
                msg_copy["content"] = collapsed_text or "[ephemeral camera frame pruned]"
                msg_copy.pop("_cached_tokens", None)
            else:
                msg_copy["content"] = new_parts

            pruned_messages[idx] = msg_copy

        return pruned_messages

    # --- Message Normalization & Turn-Safe Sliding Window Pruner ---

    def _normalize_messages_list(self, messages: Any) -> list[dict[str, Any]]:
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except Exception:
                return [{"role": "user", "content": messages}]

        if isinstance(messages, dict):
            if "messages" in messages and isinstance(messages["messages"], list):
                messages = messages["messages"]
            elif "role" in messages:
                messages = [messages]
            else:
                return [{"role": "user", "content": json.dumps(messages)}]

        flat: list[dict[str, Any]] = []
        if isinstance(messages, list):
            for item in messages:
                if isinstance(item, list):
                    for sub in item:
                        if isinstance(sub, dict) and "role" in sub:
                            flat.append(dict(sub))
                        elif isinstance(sub, str):
                            flat.append({"role": "user", "content": sub})
                elif isinstance(item, dict):
                    if "role" in item:
                        flat.append(dict(item))
                    elif "messages" in item and isinstance(item["messages"], list):
                        for sub in item["messages"]:
                            if isinstance(sub, dict) and "role" in sub:
                                flat.append(dict(sub))
                    else:
                        flat.append({"role": "user", "content": json.dumps(item)})
                elif isinstance(item, str):
                    flat.append({"role": "user", "content": item})

        return flat if flat else [{"role": "user", "content": str(messages)}]

    def prepare_budgeted_payload(
        self,
        messages: Any,
        requested_max_new_tokens: int,
        apply_vision_pruning: bool = True,
    ) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
        effective_n_ctx = self.get_effective_n_ctx()
        normalized = self._normalize_messages_list(messages)

        working_msgs = (
            self.prune_ephemeral_vision_frames(normalized)
            if apply_vision_pruning
            else normalized
        )

        pinned_msgs: list[dict[str, Any]] = []
        chat_turns: list[dict[str, Any]] = []

        for m in working_msgs:
            if m.get("role") in ("developer", "system"):
                pinned_msgs.append(dict(m))
            else:
                chat_turns.append(dict(m))

        bank_text, bank_tokens = self._get_context_bank_block()
        if bank_text:
            if pinned_msgs and isinstance(pinned_msgs[0].get("content"), str):
                combined_sys = f"{pinned_msgs[0]['content']}\n\n{bank_text}"
                pinned_msgs[0] = {"role": pinned_msgs[0]["role"], "content": combined_sys}
            else:
                pinned_msgs.append({"role": "developer", "content": bank_text})

        pinned_tokens = sum(self.count_message_tokens(m) for m in pinned_msgs)

        desired_gen_tokens = max(32, int(requested_max_new_tokens))
        max_prompt_budget = (
            effective_n_ctx - desired_gen_tokens - self.budget.safety_margin
        )
        available_history_budget = max(512, max_prompt_budget - pinned_tokens)

        kept_turns_reversed: list[dict[str, Any]] = []
        used_history_tokens = 0

        idx = len(chat_turns) - 1
        if idx >= 0:
            latest_msg = chat_turns[idx]
            used_history_tokens += self.count_message_tokens(latest_msg)
            kept_turns_reversed.append(latest_msg)
            idx -= 1

        while idx >= 0:
            curr_msg = chat_turns[idx]
            role = curr_msg.get("role")

            if (
                role in ("assistant", "model")
                and idx - 1 >= 0
                and chat_turns[idx - 1].get("role") == "user"
            ):
                user_msg = chat_turns[idx - 1]
                pair_tokens = (
                    self.count_message_tokens(curr_msg)
                    + self.count_message_tokens(user_msg)
                )
                if used_history_tokens + pair_tokens <= available_history_budget:
                    kept_turns_reversed.append(curr_msg)
                    kept_turns_reversed.append(user_msg)
                    used_history_tokens += pair_tokens
                    idx -= 2
                else:
                    break
            else:
                msg_tokens = self.count_message_tokens(curr_msg)
                if used_history_tokens + msg_tokens <= available_history_budget:
                    kept_turns_reversed.append(curr_msg)
                    used_history_tokens += msg_tokens
                    idx -= 1
                else:
                    break

        kept_turns = list(reversed(kept_turns_reversed))

        while len(kept_turns) > 1 and kept_turns[0].get("role") in ("assistant", "model"):
            dropped = kept_turns.pop(0)
            used_history_tokens -= self.count_message_tokens(dropped)

        clean_messages: list[dict[str, Any]] = []
        for m in pinned_msgs + kept_turns:
            clean_messages.append({k: v for k, v in m.items() if not k.startswith("_")})

        total_prompt_tokens = pinned_tokens + used_history_tokens + 2
        safe_max_new_tokens = max(
            16,
            min(
                int(requested_max_new_tokens),
                effective_n_ctx - total_prompt_tokens - self.budget.safety_margin,
            ),
        )

        telemetry = {
            "n_ctx": effective_n_ctx,
            "pinned_tokens": pinned_tokens,
            "context_bank_tokens": bank_tokens,
            "history_tokens": used_history_tokens,
            "total_prompt_tokens": total_prompt_tokens,
            "safe_max_new_tokens": safe_max_new_tokens,
            "messages_kept": len(clean_messages),
            "messages_dropped": max(0, len(working_msgs) - len(clean_messages)),
        }
        return clean_messages, safe_max_new_tokens, telemetry

    def get_token_telemetry(
        self, messages: Any, requested_max_new_tokens: int = 512
    ) -> dict[str, int]:
        _, _, telemetry = self.prepare_budgeted_payload(
            messages=messages,
            requested_max_new_tokens=requested_max_new_tokens,
        )
        return telemetry

    # =========================================================================
    # CORE INFERENCE & STREAMING ENDPOINTS
    # =========================================================================

    def inference(self, messages, max_new_tokens: int, debug: bool = False) -> str:
        resp = self.inference_and_get_response_object(messages, max_new_tokens, debug=debug)
        return str(resp["choices"][0]["message"]["content"]).strip()

    def emote_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = False,
        debug: bool = args.verbose,
    ):
        try:
            structured_emotion_output_schema: dict = {
                "type": "object",
                "properties": {
                    "emotion": {
                        "type": "string",
                        "enum": ["angry", "disgust", "fear", "happy", "neutral", "sad"],
                    },
                    "statement": {"type": "string"},
                },
                "required": ["emotion", "statement"],
            }

            _i = time.time()
            with self.inference_lock:
                budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                    messages=messages,
                    requested_max_new_tokens=max_new_tokens,
                )

                payload: dict = {
                    "messages": budgeted_messages,
                    "max_tokens": int(safe_max_tokens),
                    "temperature": float(temperature),
                    "top_p": float(top_p),
                    "stop": self.TARGET_STOPS,
                    "stream": bool(stream),
                    "repeat_penalty": 1.15,
                    "frequency_penalty": 0.3,
                    "presence_penalty": 0.3,
                    "response_format": {
                        "type": "json_object",
                        "schema": structured_emotion_output_schema,
                    },
                }

                _response = self.model.create_chat_completion(**payload)

            if debug:
                printTotalRuntime(_i, "emote_inference")
            return _response

        except Exception as e:
            print(f"\n[SERVER ERROR in emote_inference]: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            raise e

    def inference_and_get_response_object(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = False,
        debug: bool = args.verbose,
    ):
        try:
            _i = time.time()
            with self.inference_lock:
                budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                    messages=messages,
                    requested_max_new_tokens=max_new_tokens,
                )

                payload: dict = {
                    "messages": budgeted_messages,
                    "max_tokens": int(safe_max_tokens),
                    "temperature": float(temperature),
                    "top_p": float(top_p),
                    "stop": self.TARGET_STOPS,
                    "stream": bool(stream),
                    "repeat_penalty": 1.15,
                    "frequency_penalty": 0.3,
                    "presence_penalty": 0.3,
                }

                _response = self.model.create_chat_completion(**payload)

            if debug and not stream:
                printTotalRuntime(_i, "inference_and_get_response_object")
            return _response

        except Exception as e:
            traceback.print_exc()
            raise e

    def stream_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = True,
        debug: bool = args.verbose,
    ) -> Generator[str, None, None]:
        with self.inference_lock:
            budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                messages=messages,
                requested_max_new_tokens=max_new_tokens,
            )

            if debug:
                print(
                    f"[TOKEN MANAGER] Prompt: {telemetry['total_prompt_tokens']:,} / "
                    f"{telemetry['n_ctx']:,} | Context Bank: {telemetry['context_bank_tokens']:,} | "
                    f"Max New: {safe_max_tokens:,} | Dropped Msgs: {telemetry['messages_dropped']}"
                )

            payload: dict = {
                "messages": budgeted_messages,
                "max_tokens": int(safe_max_tokens),
                "temperature": float(temperature),
                "top_p": float(top_p),
                "stop": self.TARGET_STOPS,
                "stream": True,
                "repeat_penalty": 1.15,
                "frequency_penalty": 0.3,
                "presence_penalty": 0.3,
            }

            stream_gen = self.model.create_chat_completion(**payload)

            for chunk in stream_gen:
                delta = chunk["choices"][0]["delta"]
                if "content" in delta and delta["content"] is not None:
                    yield delta["content"]

    def stream_sentence_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        min_sentence_chars: int = 18,
        debug: bool = args.verbose,
    ) -> Generator[str, None, None]:
        buffer = ""
        token_gen = self.stream_inference(
            messages=messages,
            max_new_tokens=max_new_tokens,
            temperature=temperature,
            top_p=top_p,
            stream=True,
            debug=debug,
        )

        for token_delta in token_gen:
            buffer += token_delta
            parts = self._SENTENCE_SPLIT_RE.split(buffer)
            if len(parts) <= 1:
                continue

            assembled = ""
            for segment in parts[:-1]:
                candidate = f"{assembled} {segment}".strip() if assembled else segment.strip()
                last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""

                if len(candidate) < min_sentence_chars or last_word in self._ABBREVIATIONS:
                    assembled = candidate
                else:
                    yield candidate
                    assembled = ""

            tail = parts[-1]
            buffer = f"{assembled} {tail}".lstrip() if assembled else tail

        final_tail = buffer.strip()
        if final_tail:
            yield final_tail

    def stream_dual_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        min_sentence_chars: int = 18,
        debug: bool = args.verbose,
    ) -> Generator[dict[str, str], None, None]:
        buffer = ""
        token_gen = self.stream_inference(
            messages=messages,
            max_new_tokens=max_new_tokens,
            temperature=temperature,
            top_p=top_p,
            stream=True,
            debug=debug,
        )

        for token_delta in token_gen:
            yield {"type": "token", "text": token_delta}
            buffer += token_delta

            parts = self._SENTENCE_SPLIT_RE.split(buffer)
            if len(parts) <= 1:
                continue

            assembled = ""
            for segment in parts[:-1]:
                candidate = f"{assembled} {segment}".strip() if assembled else segment.strip()
                last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""

                if len(candidate) < min_sentence_chars or last_word in self._ABBREVIATIONS:
                    assembled = candidate
                else:
                    yield {"type": "sentence", "text": candidate}
                    assembled = ""

            tail = parts[-1]
            buffer = f"{assembled} {tail}".lstrip() if assembled else tail

        final_tail = buffer.strip()
        if final_tail:
            yield {"type": "sentence", "text": final_tail}

    # =========================================================================
    # MULTIMODAL ENDPOINTS (IMAGE, VIDEO MJPEG, & AUDIO)
    # =========================================================================

    def image_inference(self, prompt: str, image_bytes: bytes):
        try:
            actual_bytes = unwrap_pyro_bytes(image_bytes)

            if actual_bytes.startswith(b"\xff\xd8\xff"):
                detected_format = "jpeg"
            elif actual_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                detected_format = "png"
            elif actual_bytes.startswith(b"RIFF") and actual_bytes[8:12] == b"WEBP":
                detected_format = "webp"
            else:
                with Image.open(BytesIO(actual_bytes)) as img:
                    detected_format = img.format.lower() if img.format else "jpeg"

            base64_image = base64.b64encode(actual_bytes).decode("ascii")
            image_data_url = f"data:image/{detected_format};base64,{base64_image}"
            sync_prompt = f"Context: The user provided this image file.\nInstruction: {prompt}"

            with self.inference_lock:
                return self.model.create_chat_completion(
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": sync_prompt},
                                {"type": "image_url", "image_url": {"url": image_data_url}},
                            ],
                        }
                    ],
                    max_tokens=512,
                    temperature=0.25,
                )

        except Exception as e:
            print(f'PROMPT:"{prompt}" [!!! SERVER CRASH DETECTED IN IMAGE INFERENCE !!!]')
            traceback.print_exc()
            raise e

    def video_inference_payload(
        self, payload: list, motion_jpeg: bytes = None, max_frames: int = 8
    ) -> dict:
        t_start = time.time()
        motion_jpeg = unwrap_pyro_bytes(motion_jpeg)

        if not motion_jpeg:
            raise ValueError("motion_jpeg payload is empty.")

        try:
            if isinstance(payload, str):
                payload = json.loads(payload)

            raw_splits = motion_jpeg.split(b"\xff\xd8")
            frames: list[bytes] = [
                b"\xff\xd8" + part for part in raw_splits[1:] if part
            ]

            total_frames = len(frames)
            if total_frames == 0:
                raise ValueError("No valid JPEG SOI markers (0xFFD8) found in motion_jpeg payload.")

            if total_frames > max_frames:
                step = total_frames / max_frames
                sampled_frames = [frames[int(i * step)] for i in range(max_frames)]
            else:
                sampled_frames = frames

            content_payload: list[dict] = [
                {
                    "type": "text",
                    "text": "Context: Video stream feed from within the operating framework.",
                }
            ]

            for frame_bytes in sampled_frames:
                b64_str = base64.b64encode(frame_bytes).decode("ascii")
                content_payload.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_str}"}}
                )

            max_tokens = getattr(self, "max_output_tokens", 150)

            messages_payload = list(payload)
            messages_payload.append(
                {
                    "role": "user",
                    "content": content_payload,
                    "_timestamp": t_start,
                }
            )

            with self.inference_lock:
                budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                    messages=messages_payload,
                    requested_max_new_tokens=max_tokens,
                    apply_vision_pruning=True,
                )

                response = self.model.create_chat_completion(
                    messages=budgeted_messages,
                    max_tokens=safe_max_tokens,
                    temperature=0.2,
                )

            if args.verbose:
                print(
                    f">>> [VIDEO_INFERENCE] Completed ({len(sampled_frames)} frames | "
                    f"Prompt: {telemetry['total_prompt_tokens']:,} tokens) "
                    f"in {time.time() - t_start:.2f}s"
                )
            return response

        except Exception as ex:
            tb = traceback.format_exc()
            if args.verbose:
                print(f"[VIDEO_INFERENCE ERROR]: {ex}\n{tb}", file=sys.stderr, flush=True)
            raise RuntimeError(f"Pyro5 video_inference failed: {ex}") from ex

    def video_inference(
        self, prompt: str, motion_jpeg: bytes = None, max_frames: int = 8
    ) -> dict:
        t_start = time.time()

        if (
            isinstance(prompt, (bytes, bytearray, dict))
            and motion_jpeg is None
            or isinstance(prompt, (bytes, bytearray, dict))
            and isinstance(motion_jpeg, str)
        ):
            prompt, motion_jpeg = str(motion_jpeg), prompt

        motion_jpeg = unwrap_pyro_bytes(motion_jpeg)

        if not motion_jpeg:
            raise ValueError("motion_jpeg payload is empty.")

        try:
            raw_splits = motion_jpeg.split(b"\xff\xd8")
            frames: list[bytes] = [
                b"\xff\xd8" + part for part in raw_splits[1:] if part
            ]

            total_frames = len(frames)
            if total_frames == 0:
                raise ValueError("No valid JPEG SOI markers (0xFFD8) found in motion_jpeg payload.")

            if total_frames > max_frames:
                step = total_frames / max_frames
                sampled_frames = [frames[int(i * step)] for i in range(max_frames)]
            else:
                sampled_frames = frames

            content_payload: list[dict] = [
                {
                    "type": "text",
                    "text": f"Context: Video stream feed from within the operating framework.\nInstruction: {prompt}",
                }
            ]

            for frame_bytes in sampled_frames:
                b64_str = base64.b64encode(frame_bytes).decode("ascii")
                content_payload.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_str}"}}
                )

            max_tokens = getattr(self, "max_output_tokens", 128)

            with self.inference_lock:
                response = self.model.create_chat_completion(
                    messages=[{"role": "user", "content": content_payload}],
                    max_tokens=max_tokens,
                    temperature=0.2,
                )

            if args.verbose:
                print(
                    f">>> [VIDEO_INFERENCE] Completed ({len(sampled_frames)} frames) "
                    f"in {time.time() - t_start:.2f}s"
                )
            return response

        except Exception as ex:
            tb = traceback.format_exc()
            if args.verbose:
                print(f"[VIDEO_INFERENCE ERROR]: {ex}\n{tb}", file=sys.stderr, flush=True)
            raise RuntimeError(f"Pyro5 video_inference failed: {ex}") from ex

    video_inference_v2 = video_inference

    def audio_inference(
        self,
        prompt: str,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype: str,
        source_numpy_ndarray_shape: tuple,
        temperature: float = 0.085,
        max_new_tokens: int = 512,
    ):
        try:
            raw_bytes = unwrap_pyro_bytes(source_numpy_ndarray_to_bytes)
            raw_array = numpy.frombuffer(raw_bytes, dtype=source_numpy_ndarray_dtype).reshape(
                source_numpy_ndarray_shape
            )

            wav_bytes = pcm16_wav_bytes_in_memory(raw_array, int(sample_rate))
            base64_audio = base64.b64encode(wav_bytes).decode("ascii")
            audio_uri = f"data:audio/wav;base64,{base64_audio}"

            instruction_messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": audio_uri}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ]

            with self.inference_lock:
                return self.model.create_chat_completion(
                    messages=instruction_messages,
                    max_tokens=max_new_tokens,
                    temperature=temperature,
                )

        except Exception as e:
            print("!!! SERVER CRASH DETECTED IN AUDIO INFERENCE !!!")
            traceback.print_exc()
            raise e

    def audio_input_inference(
        self,
        messages: list,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype: str,
        source_numpy_ndarray_shape: tuple,
        return_full_response: bool = False,
        max_new_tokens: int = 512,
    ):
        try:
            raw_bytes = unwrap_pyro_bytes(source_numpy_ndarray_to_bytes)
            raw_array = numpy.frombuffer(raw_bytes, dtype=source_numpy_ndarray_dtype).reshape(
                source_numpy_ndarray_shape
            )

            wav_bytes = pcm16_wav_bytes_in_memory(raw_array, int(sample_rate))
            base64_audio = base64.b64encode(wav_bytes).decode("ascii")
            audio_uri = f"data:audio/wav;base64,{base64_audio}"

            local_messages = list(messages)
            local_messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": audio_uri}},
                        {"type": "text", "text": "Respond to the user's spoken audio input."},
                    ],
                    "_timestamp": time.time(),
                }
            )

            with self.inference_lock:
                budgeted_messages, safe_max_tokens, _ = self.prepare_budgeted_payload(
                    messages=local_messages,
                    requested_max_new_tokens=max_new_tokens,
                    apply_vision_pruning=True,
                )
                response = self.model.create_chat_completion(
                    messages=budgeted_messages,
                    max_tokens=safe_max_tokens,
                    temperature=0.1,
                )

            if return_full_response:
                return response
            if isinstance(response, dict) and "choices" in response:
                return response["choices"][0]["message"]["content"].strip()
            return str(response).strip()

        except Exception as e:
            print("!!! SERVER CRASH DETECTED IN AUDIO INPUT INFERENCE !!!")
            traceback.print_exc()
            raise e

    # =========================================================================
    # DEDICATED DYNAMIC TOOLING / FUNCTION CALLING ENGINE
    # =========================================================================

    def _load_ai_function_lib(
        self, lib_dir: str = "/python/ai_function_lib", force_reload: bool = False
    ) -> dict[str, Any]:
        cache_attr = "_cached_tool_registries"
        if not hasattr(self, cache_attr) or getattr(self, cache_attr) is None:
            setattr(self, cache_attr, {})

        registries: dict[str, dict[str, Any]] = getattr(self, cache_attr)
        if not force_reload and lib_dir in registries:
            return registries[lib_dir]

        type_map: dict[str, str] = {
            "str": "string",
            "int": "integer",
            "float": "number",
            "bool": "boolean",
            "list": "array",
            "dict": "object",
        }

        callables: dict[str, Any] = {}
        manifest: list[dict[str, Any]] = []
        canonical_names: list[str] = []
        all_arg_properties: dict[str, Any] = {}

        ignored_helpers = {"is_included"}

        lib_path = Path(lib_dir)
        if lib_path.is_dir():
            for py_file in sorted(lib_path.glob("*.py")):
                if py_file.name.startswith("_"):
                    continue

                module_name = py_file.stem
                try:
                    spec = importlib.util.spec_from_file_location(module_name, py_file)
                    if not spec or not spec.loader:
                        continue
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                except Exception as e:
                    print(f"[FUNCTION_INFERENCE WARNING] Failed loading {py_file}: {e}")
                    continue

                for func_name, func in inspect.getmembers(module, inspect.isfunction):
                    if (
                        func.__module__ != module_name
                        or func_name.startswith("_")
                        or func_name in ignored_helpers
                    ):
                        continue

                    dot_name = f"{module_name}.{func_name}"
                    safe_name = f"{module_name}__{func_name}"

                    callables[dot_name] = func
                    callables[safe_name] = func
                    callables[func_name] = func
                    canonical_names.append(dot_name)

                    sig = inspect.signature(func)
                    doc = inspect.getdoc(func) or f"Executes {dot_name}"

                    try:
                        hints = get_type_hints(func)
                    except Exception:
                        hints = {}

                    params_info: dict[str, Any] = {}
                    required_params: list[str] = []

                    for p_name, param in sig.parameters.items():
                        if p_name in ("self", "cls"):
                            continue
                        hint = hints.get(p_name, str)
                        origin = getattr(hint, "__origin__", hint)
                        origin_name = getattr(origin, "__name__", str(origin)).lower()
                        json_type = type_map.get(origin_name, "string")

                        p_meta: dict[str, Any] = {"type": json_type}
                        if param.default is not inspect.Parameter.empty:
                            if param.default is not None:
                                p_meta["default"] = param.default
                        else:
                            required_params.append(p_name)

                        params_info[p_name] = p_meta
                        all_arg_properties[p_name] = {"type": json_type}

                    manifest.append(
                        {
                            "function": dot_name,
                            "description": doc,
                            "parameters": params_info,
                            "required": required_params,
                        }
                    )

        registry_entry = {
            "callables": callables,
            "manifest": manifest,
            "canonical_names": canonical_names,
            "all_arg_properties": all_arg_properties,
        }
        registries[lib_dir] = registry_entry
        if self.verbose or force_reload:
            print(
                f"[FUNCTION_INFERENCE] Loaded {len(canonical_names)} tools from {lib_dir}: {canonical_names}"
            )
        return registry_entry

    def function_inference(
        self,
        messages,
        max_new_tokens: int = 512,
        temperature: float = 0.05,
        lib_dir: str = args.ai_function_lib,
        reload_tools: bool = False,
        synthesize_response: bool = True,
        debug: bool = args.verbose,
    ) -> dict[str, Any]:
        try:
            registry = self._load_ai_function_lib(lib_dir=lib_dir, force_reload=reload_tools)
            callables = registry["callables"]
            manifest = registry["manifest"]
            canonical_names = registry["canonical_names"]
            all_arg_properties = registry["all_arg_properties"]

            normalized_messages = self._normalize_messages_list(messages)

            routing_prompt = (
                "You are a function-calling router with access to the following Python functions:\n"
                f"{json.dumps(manifest, indent=2)}\n\n"
                "Analyze the user's request:\n"
                "1. If a function in the list can fulfill the request, set 'call_function' to true, "
                "set 'function_name' to the exact 'filename.function' name, and populate 'arguments' with the required key-value pairs.\n"
                "2. If no function applies, set 'call_function' to false, set 'function_name' to 'none', "
                "and provide your response in 'direct_reply'."
            )

            router_messages = [
                {"role": "developer", "content": routing_prompt}
            ] + normalized_messages

            router_schema: dict = {
                "type": "object",
                "properties": {
                    "call_function": {"type": "boolean"},
                    "function_name": {
                        "type": "string",
                        "enum": canonical_names + ["none"],
                    },
                    "arguments": {
                        "type": "object",
                        "properties": all_arg_properties,
                    },
                    "direct_reply": {"type": "string"},
                },
                "required": ["call_function", "function_name", "arguments"],
            }

            _i = time.time()
            with self.inference_lock:
                budgeted_router_msgs, safe_router_max_tokens, _ = self.prepare_budgeted_payload(
                    messages=router_messages,
                    requested_max_new_tokens=max_new_tokens,
                )

                router_payload: dict = {
                    "messages": budgeted_router_msgs,
                    "max_tokens": int(safe_router_max_tokens),
                    "temperature": float(temperature),
                    "top_p": 0.95,
                    "stop": self.TARGET_STOPS,
                    "stream": False,
                    "response_format": {
                        "type": "json_object",
                        "schema": router_schema,
                    },
                }

                router_resp = self.model.create_chat_completion(**router_payload)

            raw_decision = self.get_text_content(router_resp)
            decision = json.loads(raw_decision)

            if debug:
                printTotalRuntime(_i, "function_inference [router pass]")
                print(f"[FUNCTION_INFERENCE DECISION]: {json.dumps(decision, indent=2)}")

            if not decision.get("call_function") or decision.get("function_name") == "none":
                return {
                    "called": False,
                    "status": "no_tool_needed",
                    "function_name": None,
                    "arguments": {},
                    "result": None,
                    "response": decision.get("direct_reply", raw_decision),
                }

            target_fn_name = decision["function_name"]
            raw_args = decision.get("arguments") or {}
            target_fn = callables.get(target_fn_name)

            if not target_fn:
                raise KeyError(f"Function '{target_fn_name}' is not registered in {lib_dir}.")

            sig = inspect.signature(target_fn)
            bound_kwargs = {k: v for k, v in raw_args.items() if k in sig.parameters}

            try:
                fn_result = target_fn(**bound_kwargs)
                exec_status = "success"
            except Exception as fn_err:
                fn_result = f"{type(fn_err).__name__}: {fn_err}"
                exec_status = "error"

            if not synthesize_response:
                return {
                    "called": True,
                    "status": exec_status,
                    "function_name": target_fn_name,
                    "arguments": bound_kwargs,
                    "result": fn_result,
                    "response": None,
                }

            synthesis_messages = normalized_messages + [
                {
                    "role": "assistant",
                    "content": f"Executed `{target_fn_name}({json.dumps(bound_kwargs)})`.",
                },
                {
                    "role": "user",
                    "content": (
                        f"Execution result ({exec_status}):\n"
                        f"{json.dumps(fn_result, default=str)}\n\n"
                        "Summarize or answer the user's request based on this output."
                    ),
                },
            ]

            model_response = self.inference_and_get_response_object(
                synthesis_messages, max_new_tokens=max_new_tokens, debug=debug
            )

            clear_console()

            final_text = str(model_response["choices"][0]["message"]["content"]).strip()
            return {
                "called": True,
                "status": exec_status,
                "function_name": target_fn_name,
                "arguments": bound_kwargs,
                "result": fn_result,
                "response": final_text,
            }

        except Exception as e:
            print(f"\n[SERVER ERROR in function_inference]: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            raise e

    def multi_inference(
        self,
        messages,
        max_new_tokens: int = 512,
        temperature: float = 0.05,
        lib_dir: str = args.ai_function_lib,
        reload_tools: bool = False,
        debug: bool = args.verbose,
    ) -> dict[str, Any]:
        """
        Dedicated Pyro5 endpoint for tool/function calling against /python/ai_function_lib.
        Accepts str, JSON str, single message dict, envelope dict {"messages": [...]},
        or list[dict] (including multi-developer payloads).
        """
        try:
            registry = self._load_ai_function_lib(lib_dir=lib_dir, force_reload=reload_tools)
            callables = registry["callables"]
            manifest = registry["manifest"]
            canonical_names = registry["canonical_names"]
            all_arg_properties = registry["all_arg_properties"]

            raw_messages = self._normalize_messages_list(messages)

            # Sanitize content values and deduplicate identical consecutive blocks
            cleaned_messages: list[dict] = []
            for msg in raw_messages:
                role = str(msg.get("role", "user")).strip().lower()
                content = msg.get("content", "")
                if isinstance(content, dict):
                    content = json.dumps(content)
                elif isinstance(content, list):
                    if not all(isinstance(part, dict) and "type" in part for part in content):
                        content = json.dumps(content)
                elif not isinstance(content, str):
                    content = str(content)

                normalized_item = {"role": role, "content": content}
                if cleaned_messages and cleaned_messages[-1] == normalized_item:
                    continue
                cleaned_messages.append(normalized_item)

            # Separate system/developer context from conversation turns
            dev_blocks: list[str] = []
            conv_turns: list[dict] = []

            for msg in cleaned_messages:
                if msg["role"] in ("developer", "system"):
                    text_val = (
                        msg["content"]
                        if isinstance(msg["content"], str)
                        else json.dumps(msg["content"])
                    )
                    dev_blocks.append(text_val)
                else:
                    conv_turns.append(msg)

            if not conv_turns and dev_blocks:
                active_user_prompt = dev_blocks.pop()
                conv_turns.append({"role": "user", "content": active_user_prompt})
            elif conv_turns and conv_turns[-1]["role"] != "user":
                conv_turns.append(
                    {"role": "user", "content": "Please proceed with the above context."}
                )

            normalized_messages: list[dict] = []
            if dev_blocks:
                normalized_messages.append(
                    {"role": "developer", "content": "\n\n".join(dev_blocks)}
                )
            normalized_messages.extend(conv_turns)

            # Build router_messages with a single combined developer prompt
            routing_prompt = (
                "You are a function-calling router with access to the following Python functions:\n"
                f"{json.dumps(manifest, indent=2)}\n\n"
                "Analyze the user's request:\n"
                "1. If a function in the list can fulfill the request, set 'call_function' to true, "
                "set 'function_name' to the exact 'filename.function' name, and populate 'arguments' with the required key-value pairs.\n"
                "2. If no function applies, set 'call_function' to false, set 'function_name' to 'none', "
                "and provide your response in 'direct_reply'."
            )

            combined_dev_prompt = (
                routing_prompt
                + (
                    "\n\n--- SESSION CONTEXT ---\n" + "\n\n".join(dev_blocks)
                    if dev_blocks
                    else ""
                )
            )

            router_conv_turns: list[dict] = []
            for turn in conv_turns:
                c = turn["content"]
                if isinstance(c, list):
                    text_parts = [
                        p.get("text", "")
                        for p in c
                        if isinstance(p, dict) and p.get("type") == "text"
                    ]
                    c = "\n".join(text_parts) if text_parts else json.dumps(c)
                router_conv_turns.append({"role": turn["role"], "content": str(c)})

            router_messages = [
                {"role": "developer", "content": combined_dev_prompt}
            ] + router_conv_turns

            router_schema: dict = {
                "type": "object",
                "properties": {
                    "call_function": {"type": "boolean"},
                    "function_name": {
                        "type": "string",
                        "enum": canonical_names + ["none"],
                    },
                    "arguments": {
                        "type": "object",
                        "properties": all_arg_properties,
                    },
                    "direct_reply": {"type": "string"},
                },
                "required": ["call_function", "function_name", "arguments"],
            }

            _i = time.time()
            with self.inference_lock:
                budgeted_router_msgs, safe_router_max_tokens, _ = self.prepare_budgeted_payload(
                    messages=router_messages,
                    requested_max_new_tokens=max_new_tokens,
                    apply_vision_pruning=False,
                )

                router_payload: dict = {
                    "messages": budgeted_router_msgs,
                    "max_tokens": int(safe_router_max_tokens),
                    "temperature": float(temperature),
                    "top_p": 0.95,
                    "stop": self.TARGET_STOPS,
                    "stream": False,
                    "response_format": {
                        "type": "json_object",
                        "schema": router_schema,
                    },
                }

                router_resp = self.model.create_chat_completion(**router_payload)

            raw_decision = self.get_text_content(router_resp)
            decision = json.loads(raw_decision)

            printTotalRuntime(_i, "function_inference [router pass]")

            if not decision.get("call_function") or decision.get("function_name") == "none":
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": decision.get("direct_reply", raw_decision),
                            }
                        }
                    ]
                }

            target_fn_name = decision["function_name"]
            raw_args = decision.get("arguments") or {}
            target_fn = callables.get(target_fn_name)

            if not target_fn:
                raise KeyError(f"Function '{target_fn_name}' is not registered in {lib_dir}.")

            sig = inspect.signature(target_fn)
            bound_kwargs = {k: v for k, v in raw_args.items() if k in sig.parameters}

            try:
                fn_result = target_fn(**bound_kwargs)
                exec_status = "success"
            except Exception as fn_err:
                fn_result = f"{type(fn_err).__name__}: {fn_err}"
                exec_status = "error"

            synthesis_messages = normalized_messages + [
                {
                    "role": "assistant",
                    "content": f"Executed `{target_fn_name}({json.dumps(bound_kwargs)})`.",
                },
                {
                    "role": "user",
                    "content": (
                        f"Execution result ({exec_status}):\n"
                        f"{json.dumps(fn_result, default=str)}\n\n"
                        "Summarize or answer the user's request based on this output."
                    ),
                },
            ]
            response = self.inference_and_get_response_object(
                synthesis_messages, max_new_tokens=max_new_tokens, debug=debug
            )
            return response["choices"][0]["message"]

        except Exception as e:
            print(f"\n[SERVER ERROR in function_inference]: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            raise e

    def close(self):
        if not getattr(self, "_model_closed", False):
            self._model_closed = True
            if hasattr(self, "model") and self.model is not None:
                self.model.close()











class InitConfig:
    @staticmethod
    def build(json_config_path: Optional[str] = None) -> "InitConfig":
        if json_config_path and Path(json_config_path).is_file():
            with open(json_config_path, "r") as conf:
                _cfg: dict = json.loads(conf.read())
                _cfg.setdefault("mmproj_file", None)
                return InitConfig(**_cfg)
        return InitConfig(
            gguf_file=args.model,
            mmproj_file=None,
            instruction_path="/python/configs/system.instructions.txt",
            threads=PHYSICAL_CORES_INT,
            port=0,
            server_name="Gemma4Server",
        )

    def __init__(
        self,
        gguf_file=None,
        mmproj_file=None,
        instruction_path=None,
        threads=PHYSICAL_CORES_INT,
        port=0,
        server_name="Gemma4Server",
        **kwargs,
    ):
        self.gguf_file = args.model if args.model else gguf_file
        self.mmproj_file = mmproj_file
        self.instruction_path = instruction_path
        self.threads = threads
        self.port = port
        self.server_name = server_name


if __name__ == "__main__":
    clear_console()
    if args.override_ctx > 0:
        print(f"context_window_size = {args.override_ctx}")

    _config: InitConfig = InitConfig.build(args.config_json_filepath)

    model = Gemma4Server(
        _config.gguf_file,
        _config.mmproj_file,
        verbose=args.verbose,
        threads=_config.threads,
        model_name=args.model,
        api_key=args.api_key,
    )
    print("[SUCCESS] Core Cloud LLM Engine Context loaded and stabilized.")

    if _config.instruction_path and Path(_config.instruction_path).is_file():
        with open(_config.instruction_path, "r") as f:
            system_instructions: str = (
                f.read()
                .strip()
                .replace("@_max_new_tokens", str(args.max_new_tokens))
            )
    else:
        system_instructions = "You are a helpful AI assistant."

    init_prompts: list[str] = [
        "State Your full designation, the time and date please."
    ]

    questions_file = Path("/python/configs/init.questions.lst")
    if questions_file.is_file():
        init_prompts.extend(
            [q for q in questions_file.read_text().splitlines() if q.strip()]
        )

    for init_prompt in init_prompts[0]:
        payload = Gemma4Server.basic_message(system_instructions, init_prompt)
        print("user:", f'"{init_prompt.strip()}"')

        _inference_time = time.time()
        for sentence in model.stream_sentence_inference(payload, args.max_new_tokens):
            print(sentence, end=" ", flush=True)
        print()
        print("inference completed in", getTotalRuntime(_inference_time))

    print(f"startup complete [{getTotalRuntime(_init_time)}]")
    print(f"kill -9 {os.getpid()}")

    model.close()
    os._exit(0)