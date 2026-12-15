#!/python/.venv/bin/python
"""
Gemma-4 Multimodal Pyro5 Inference Server  (hardware-agnostic llama-server client)

This class keeps the exact Pyro5-exposed API of the per-hardware Gemma4Server
variants, but contains NO hardware tuning and does NOT load a model in-process.
All inference is delegated to a running `llama-server` over its HTTP API.

Hardware specifics (GPU layers, batch sizes, KV-cache type, context size, threads,
flash-attention, parallel slots) now live ONLY in the `llama-server` command line
for each host. This file is identical on every machine.

Retained features:
  Token Budget Manager, Ephemeral Vision Pruning, Context Bank, Sentence Streaming,
  structured (JSON-schema) emote output, and /python/ai_function_lib tool calling.

Config JSON (all keys except instruction_path optional for this file):
  {
    "instruction_path": "/python/configs/instructions.txt",
    "llama_server_url": "http://127.0.0.1:8080",
    "llama_server_api_key": null,
    "slot_map": {"chat": 0, "router": 1, "vision": 2, "emote": 3},
    "developer_role": "system",
    "request_timeout": 600,
    "startup_timeout": 900,
    "port": 9090, "server_name": "gemma4",
    "gguf_file": "...", "mmproj_file": "...", "threads": 8     <- accepted, ignored
  }
"""

import argparse
import atexit
import base64
import faulthandler
import functools
import hashlib
import importlib.util
import inspect
import json
import os
import random
import re
import signal
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Generator, Iterator, Optional, get_type_hints

import colorama
import numpy
import Pyro5.api
import requests
from requests.adapters import HTTPAdapter

Pyro5.config.DETAILED_TRACEBACK = True
faulthandler.enable()

DEFAULT_LLAMA_SERVER_URL = "http://127.0.0.1:8080"

try:
    parser = argparse.ArgumentParser(description="Gemma-4 Pyro5 Inference Server (llama-server backend)")
    parser.add_argument("-c", "--config_json_filepath", type=str, required=True, help="/path/to/config.json")
    parser.add_argument("-afl", "--ai_function_lib", type=str, required=False, default="/python/ai_function_lib", help="/path/to/python/scripts/dir")
    parser.add_argument("-d", "--verbose", action="store_true")
    parser.add_argument("-use_cache", "--use_cache", action="store_true", help="(kept for compatibility; llama-server caches prompts itself)")
    parser.add_argument("-ctx", "--override_ctx", type=int, required=False, default=0, help="cap the context budget (cannot exceed llama-server's per-slot n_ctx)")
    parser.add_argument("-mxt", "--max_new_tokens", type=int, required=False, default=50, help="max_new_tokens (default 50)")
    parser.add_argument("-url", "--server_url", type=str, required=False, default="", help="llama-server base URL (overrides config / $LLAMA_SERVER_URL)")
    args = parser.parse_args()
    os.makedirs(args.ai_function_lib, exist_ok=True)
except Exception as e:
    print(f"error parsing arguments: {e}", file=sys.stderr)
    sys.exit(1)

MAX_N_CTX_SIZE: int = 1_048_576   # a sanity ceiling only: llama-server's own n_ctx per slot is the real limit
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
    """Zero-dependency in-memory PCM_16 WAV encoder."""
    import struct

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
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_size, b"WAVE", b"fmt ", 16, 1,
        channels, sample_rate, sample_rate * channels * 2, channels * 2, 16,
        b"data", data_size,
    )
    return header + raw_pcm


# =============================================================================
# llama-server HTTP client
# =============================================================================

class LlamaServerError(RuntimeError):
    pass


class LlamaServerClient:
    """Thin, thread-safe client for llama-server's native + OpenAI-compatible endpoints."""

    def __init__(self, base_url: str, api_key: Optional[str] = None, timeout: float = 600.0, pool_size: int = 32):
        base_url = base_url.rstrip("/")
        if base_url.endswith("/v1"):
            base_url = base_url[:-3]
        self.base_url = base_url
        self.timeout = timeout
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
        if api_key:
            self.session.headers["Authorization"] = f"Bearer {api_key}"

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    @staticmethod
    def _raise_for(resp: requests.Response):
        if resp.status_code >= 400:
            try:
                body: Any = resp.json()
            except Exception:
                body = resp.text[:2000]
            raise LlamaServerError(
                f"llama-server {resp.request.method} {resp.url} -> HTTP {resp.status_code}: {body}"
            )

    def wait_until_ready(self, timeout_s: float = 900.0, poll_s: float = 1.0, verbose: bool = False):
        """Blocks until /health returns 200 (llama-server returns 503 while the model loads)."""
        deadline = time.time() + timeout_s
        last = "no response"
        announced = False
        while True:
            try:
                r = self.session.get(self._url("/health"), timeout=5)
                if r.status_code == 200:
                    return
                last = f"HTTP {r.status_code}"
            except requests.RequestException as e:
                last = f"{type(e).__name__}: {e}"
            if time.time() >= deadline:
                raise LlamaServerError(f"llama-server at {self.base_url} not ready after {timeout_s:.0f}s ({last})")
            if not announced or verbose:
                print(f"[llama-server] waiting for {self.base_url} ({last}) ...", flush=True)
                announced = True
            time.sleep(poll_s)

    def props(self) -> dict:
        r = self.session.get(self._url("/props"), timeout=10)
        self._raise_for(r)
        return r.json()

    def slots(self) -> list:
        r = self.session.get(self._url("/slots"), timeout=10)
        self._raise_for(r)
        return r.json()

    def tokenize(self, text: str, add_special: bool = False) -> list:
        r = self.session.post(
            self._url("/tokenize"),
            json={"content": text, "add_special": add_special},
            timeout=self.timeout,
        )
        self._raise_for(r)
        return r.json().get("tokens", [])

    def chat(self, payload: dict) -> dict:
        body = dict(payload)
        body["stream"] = False
        r = self.session.post(self._url("/v1/chat/completions"), json=body, timeout=self.timeout)
        self._raise_for(r)
        return r.json()

    def chat_stream(self, payload: dict) -> Iterator[dict]:
        """Yields OpenAI-style chat.completion.chunk dicts parsed from the SSE stream."""
        body = dict(payload)
        body["stream"] = True
        with self.session.post(
            self._url("/v1/chat/completions"), json=body, stream=True, timeout=self.timeout
        ) as r:
            self._raise_for(r)
            for raw in r.iter_lines():
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                chunk = json.loads(data)
                if isinstance(chunk, dict) and "error" in chunk:
                    raise LlamaServerError(f"llama-server stream error: {chunk['error']}")
                yield chunk

    def close(self):
        self.session.close()


# =============================================================================
# Budgeting dataclasses
# =============================================================================

@dataclass
class TokenBudgetConfig:
    """Dedicated token budgets per pane (supports 65k, 91k, and 128k n_ctx ceilings)."""
    max_n_ctx: int = 91_000
    system_budget: int = 1_500
    context_bank_budget: int = 40_000       # 'M' key uploaded code/files ceiling
    vision_frame_budget: int = 4_000        # 'V' key historical camera frame ceiling
    max_active_vision_frames: int = 3       # Keep only 1-3 recent frames in past turns
    vision_ttl_seconds: float = 45.0        # Strip historical frames older than TTL (0 = off)
    estimated_tokens_per_image: int = 1024  # Conservative estimate per multimodal block
    jinja_turn_overhead: int = 14           # <start_of_turn>user\n ... <end_of_turn>\n
    safety_margin: int = 512                # Headroom to prevent KV / n_ctx boundary crashes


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
        audio_array = numpy.frombuffer(raw_bytes, dtype=audio_payload["dtype"]).reshape(audio_payload["shape"])
        return MediaServer.save_wav(audio_array, sample_rate)

    @staticmethod
    def save_wav(audio_array: numpy.ndarray, sample_rate) -> str:
        import soundfile  # lazy: only needed by this legacy helper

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


# =============================================================================
# Pyro5-safe errors
# =============================================================================
# Pyro5's serpent serializer can only send Python's built-in exception classes. Any other
# exception (LlamaServerError, PIL.UnidentifiedImageError, json.JSONDecodeError, ...) would reach
# the client as "SerializeError: unsupported serialized class". The exposed methods therefore
# re-raise those as RuntimeError("TypeName: message"). Names and signatures are unchanged.

def _pyro_safe_exception(e: Exception) -> Exception:
    if type(e).__module__ == "builtins":
        return e
    return RuntimeError(f"{type(e).__name__}: {e}")


def _pyro_safe_iter(it):
    try:
        yield from it
    except Exception as e:
        safe = _pyro_safe_exception(e)
        if safe is e:
            raise
        raise safe from e


def _pyro_safe(func):
    if inspect.isgeneratorfunction(func):
        @functools.wraps(func)
        def gen_wrapper(*a, **kw):
            yield from _pyro_safe_iter(func(*a, **kw))
        return gen_wrapper

    @functools.wraps(func)
    def wrapper(*a, **kw):
        try:
            result = func(*a, **kw)
        except Exception as e:
            safe = _pyro_safe_exception(e)
            if safe is e:
                raise
            raise safe from e
        # e.g. emote_inference(stream=True) returns llama-server's chunk iterator
        if inspect.isgenerator(result):
            return _pyro_safe_iter(result)
        return result
    return wrapper


def _pyro_safe_methods(cls):
    """Wraps every public method of cls with _pyro_safe (static methods are left alone)."""
    for name, attr in list(vars(cls).items()):
        if not name.startswith("_") and inspect.isfunction(attr):
            setattr(cls, name, _pyro_safe(attr))
    return cls


# =============================================================================
# Gemma4Server  (same Pyro5 API as the hardware-specific variants)
# =============================================================================

@Pyro5.api.expose
@_pyro_safe_methods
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

    # Common abbreviations so sentence streaming never cuts TTS mid-sentence
    _ABBREVIATIONS = {
        "mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.", "vs.",
        "etc.", "e.g.", "i.e.", "fig.", "inc.", "ltd.", "co.", "corp.",
        "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.", "sep.",
        "sept.", "oct.", "nov.", "dec.", "py.", "v."
    }
    # Titles and the like never end a sentence ("Dr. Smith"). The other abbreviations can ("at Acme Inc. He ..."):
    # they end one when the next word is a usual sentence start. Before 2026-12-01 none of them ever ended one, so
    # "... Acme Inc. He operates ... Main St. His work ..." reached TTS as a single chunk.
    _NEVER_ENDS = {"mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "vs.", "e.g.", "i.e.", "fig.", "v.", "rev.", "gen.",
                   "capt.", "sen.", "rep.", "gov.", "lt.", "col.", "sgt.", "mt.", "fr.", "no."}
    _SENTENCE_STARTS = {
        "i", "he", "she", "it", "we", "they", "you", "the", "a", "an", "this", "that", "these", "those", "there",
        "his", "her", "its", "our", "their", "my", "your", "but", "and", "so", "then", "now", "also", "however",
        "still", "yet", "meanwhile", "today", "yesterday", "tomorrow", "in", "on", "at", "for", "after", "before",
        "when", "while", "if", "as", "since", "what", "who", "how", "why", "where", "there's", "it's", "i'm",
        "he's", "she's", "that's", "we're", "they're", "you're", "let's", "please", "yes", "no", "okay", "ok",
    }

    _AUDIO_GUIDE = "You can hear the audio clip the user attaches. Answer about what is said or heard in it."

    @classmethod
    def _abbreviation_ends_sentence(cls, last_word: str, following: str, complete: bool) -> Optional[bool]:
        """After an abbreviation: True = a sentence ends here, False = it does not, None = wait for more text
        (the next word is still arriving). `following` is the text after the space; complete = nothing more follows."""
        if last_word in cls._NEVER_ENDS:
            return False
        nxt = following.lstrip()
        word = re.match(r"[A-Za-z']+", nxt)
        if not word or (word.end() == len(nxt) and not complete):
            return None if not complete else False        # the word is not finished yet
        return word.group(0)[0].isupper() and word.group(0).lower() in cls._SENTENCE_STARTS

    _SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

    # Default sampling shared by the conversational endpoints
    _CHAT_PENALTIES = {"repeat_penalty": 1.15, "frequency_penalty": 0.3, "presence_penalty": 0.3}
    _NO_PENALTIES = {"repeat_penalty": 1.0, "frequency_penalty": 0.0, "presence_penalty": 0.0}
    # Image, video and audio questions: describing frames repeats words by nature, and the chat
    # penalties pushed E2B off the answer (motion seen in 2 of 6 runs with them, 4 of 6 without).
    _MEDIA_PENALTIES = _NO_PENALTIES

    _EMOTE_FIELD_NOTE = (
        'Reply with JSON only: {"emotion": the emotion your reply expresses, one of angry, disgust, '
        'fear, happy, neutral, sad; "statement": what you say to the user}.'
    )

    @staticmethod
    def _with_developer_note(messages: list[dict[str, Any]], note: str) -> list[dict[str, Any]]:
        """Appends note to the leading developer/system message (or adds one), without mutating messages."""
        out = [dict(m) for m in messages]
        if out and out[0].get("role") in ("developer", "system") and isinstance(out[0].get("content"), str):
            out[0]["content"] = f"{out[0]['content']}\n\n{note}"
        else:
            out.insert(0, {"role": "developer", "content": note})
        return out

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
        return str(response["choices"][0]["message"].get("content") or "").strip()

    def __init__(
        self,
        gguf_file: Optional[str] = None,       # accepted for compatibility; the server owns the model
        mmproj_file: Optional[str] = None,     # accepted for compatibility; the server owns the projector
        verbose: bool = False,
        threads: Optional[int] = None,         # accepted for compatibility; ignored
        override_ctx: int = args.override_ctx,
        server_url: Optional[str] = None,
        api_key: Optional[str] = None,
        slot_map: Optional[dict[str, int]] = None,
        developer_role: Optional[str] = "system",
        chat_template_kwargs: Optional[dict] = None,
        request_timeout: float = 600.0,
        startup_timeout: float = 900.0,
    ):
        global _ACTIVE_SERVER_INSTANCE
        self.is_ready: bool = False
        self.gguf_file = gguf_file
        self.mmproj_file = mmproj_file
        self.media = MediaServer()
        self.verbose = verbose
        self.device = "llama-server"
        self.threads = threads
        # Guards only in-process state (token cache, context bank). Inference itself is NOT
        # serialized here: llama-server schedules concurrent requests across its slots.
        self.inference_lock = threading.RLock()
        self._model_closed = False

        # Precedence: -url on the command line, then the config file / constructor
        # argument, then $LLAMA_SERVER_URL, then the default.
        self.server_url = (
            args.server_url
            or server_url
            or os.environ.get("LLAMA_SERVER_URL")
            or DEFAULT_LLAMA_SERVER_URL
        )
        self.slot_map: dict[str, int] = dict(slot_map or {})
        # Role that 'developer' messages are sent as. "system" is understood by every chat
        # template; set to None to pass 'developer' through unchanged.
        self.developer_role = developer_role
        self.chat_template_kwargs = (
            dict(chat_template_kwargs)
            if chat_template_kwargs is not None
            else {"enable_thinking": False, "preserved_thinking": True}
        )

        self.client = LlamaServerClient(self.server_url, api_key=api_key, timeout=request_timeout)
        print(f"Connecting to llama-server at {self.client.base_url} ...")
        self.client.wait_until_ready(timeout_s=startup_timeout, verbose=verbose)

        props: dict = {}
        try:
            props = self.client.props()
        except Exception as e:
            print(f"[WARN] could not read /props: {e}")

        server_n_ctx = int((props.get("default_generation_settings") or {}).get("n_ctx") or 0)
        if server_n_ctx <= 0:
            try:
                slots = self.client.slots()
                if slots:
                    server_n_ctx = int(slots[0].get("n_ctx") or 0)
            except Exception:
                pass
        if server_n_ctx <= 0:
            server_n_ctx = override_ctx if override_ctx > 0 else 32_768
            print(f"[WARN] llama-server did not report n_ctx; assuming {server_n_ctx}")
        self.server_n_ctx = server_n_ctx

        modalities = props.get("modalities")
        if isinstance(modalities, dict):
            self.supports_vision = bool(modalities.get("vision"))
            self.supports_audio = bool(modalities.get("audio"))
        else:  # older servers: unknown, let the server decide
            self.supports_vision = True
            self.supports_audio = True

        self.server_model = props.get("model_path") or props.get("model_alias") or "unknown"
        self.total_slots = int(props.get("total_slots") or 1)

        target_n_ctx = min(server_n_ctx, MAX_N_CTX_SIZE)
        if override_ctx > 0:
            target_n_ctx = min(override_ctx, target_n_ctx)
        self.target_n_ctx = target_n_ctx

        print(
            f"[SUCCESS] Backend: llama-server | Model: {Path(str(self.server_model)).name} | "
            f"Slots: {self.total_slots} | n_ctx/slot: {server_n_ctx} | Budget ctx: {target_n_ctx} | "
            f"Vision: {self.supports_vision} | Audio: {self.supports_audio}"
        )

        # The budget follows the server's real context (2026-12-01: the fixed 91,000 and 40,000 caps were set for
        # small hosts, whose servers report small contexts anyway; they held a 131K-per-slot GPU host back).
        effective_budget_ctx = target_n_ctx
        scaled_bank_budget = max(4_096, int(effective_budget_ctx * 0.45))
        self.budget = TokenBudgetConfig(
            max_n_ctx=effective_budget_ctx,
            context_bank_budget=scaled_bank_budget,
        )
        self._token_cache: dict[str, int] = {}
        self._context_bank: dict[str, ContextBankItem] = {}
        _ACTIVE_SERVER_INSTANCE = self
        self.is_ready = True

    # =========================================================================
    # REQUEST BUILDING
    # =========================================================================

    @staticmethod
    def _audio_part_from_data_uri(url: str) -> Optional[dict]:
        """Converts legacy `image_url` audio data URIs into llama-server `input_audio` parts."""
        m = re.match(r"^data:audio/([\w.+-]+);base64,(.*)$", url, re.DOTALL)
        if not m:
            return None
        fmt = m.group(1).lower()
        fmt = {"x-wav": "wav", "wave": "wav", "mpeg": "mp3"}.get(fmt, fmt)
        return {"type": "input_audio", "input_audio": {"data": m.group(2), "format": fmt}}

    def _to_server_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            msg = {k: v for k, v in m.items() if not str(k).startswith("_")}
            if self.developer_role and msg.get("role") == "developer":
                msg["role"] = self.developer_role
            content = msg.get("content")
            if isinstance(content, list):
                parts = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        img = part.get("image_url")
                        url = img.get("url", "") if isinstance(img, dict) else str(img or "")
                        audio = self._audio_part_from_data_uri(url)
                        parts.append(audio if audio else part)
                    else:
                        parts.append(part)
                msg["content"] = parts
            out.append(msg)
        return out

    def _chat_payload(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int,
        slot_key: Optional[str] = None,
        **sampling: Any,
    ) -> dict:
        payload: dict = {
            "messages": self._to_server_messages(messages),
            "max_tokens": int(max_tokens),
            "cache_prompt": True,
        }
        if self.chat_template_kwargs:
            payload["chat_template_kwargs"] = self.chat_template_kwargs
        for k, v in sampling.items():
            if v is not None:
                payload[k] = v
        if payload.get("response_format"):
            # Gemma 4 opens its thinking channel under a JSON grammar even with
            # enable_thinking=False, then runs out of tokens with empty content
            # (8 of 10 emote calls on 2026-11-28). A zero thinking budget keeps it out.
            payload.setdefault("thinking_budget_tokens", 0)
        slot = self.slot_map.get(slot_key) if slot_key else None
        if slot is not None:
            payload["id_slot"] = int(slot)
        return payload

    def _complete(self, payload: dict, stream: bool = False):
        """Non-stream -> OpenAI chat.completion dict. Stream -> iterator of chunk dicts."""
        if stream:
            return self.client.chat_stream(payload)
        return self.client.chat(payload)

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
            max_safe_bank = max(0, self.get_effective_n_ctx() - self.budget.system_budget - self.budget.safety_margin - 1024)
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
        """Active context ceiling: llama-server per-slot n_ctx bounded by budget.max_n_ctx."""
        return min(getattr(self, "target_n_ctx", 65536), self.budget.max_n_ctx)

    def count_text_tokens(self, text: str, add_bos: bool = False) -> int:
        """Exact token count via llama-server /tokenize, SHA-256 cached."""
        if not text:
            return 0

        cache_key = hashlib.sha256(f"{int(add_bos)}:{text}".encode("utf-8")).hexdigest()
        cached = self._token_cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            count = len(self.client.tokenize(text, add_special=add_bos))
        except Exception as e:
            if self.verbose:
                print(f"[WARN] /tokenize failed ({e}); estimating")
            return max(1, len(text) // 4)  # don't cache estimates

        with self.inference_lock:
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
        """Tokens for one chat message (turn overhead + text + estimated multimodal blocks)."""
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
                elif p_type in ("image_url", "input_audio"):
                    total += self.budget.estimated_tokens_per_image
        else:
            total += self.count_text_tokens(json.dumps(content, default=str), add_bos=False)

        if not self._message_has_image(message):
            message["_cached_tokens"] = total
        return total

    # --- Context Bank ('M' key) Pyro5 Endpoints ---

    def add_to_context_bank(self, filename: str, content: str) -> dict[str, Any]:
        """Measures an uploaded file on upload and enforces the Context Bank ceiling."""
        formatted = f"--- FILE: {filename} ---\n{content}\n--- END FILE: {filename} ---\n"
        file_tokens = self.count_text_tokens(formatted, add_bos=False)

        with self.inference_lock:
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
                filename=filename, content=formatted, token_count=file_tokens,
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
        with self.inference_lock:
            return self._context_bank.pop(filename, None) is not None

    def clear_context_bank(self) -> dict[str, Any]:
        with self.inference_lock:
            self._context_bank.clear()
        return {"cleared": True, "total_bank_tokens": 0}

    def get_context_bank_status(self) -> dict[str, Any]:
        with self.inference_lock:
            files = {k: v.token_count for k, v in self._context_bank.items()}
        total = sum(files.values())
        return {
            "files": files,
            "total_bank_tokens": total,
            "budget": self.budget.context_bank_budget,
            "remaining_tokens": max(0, self.budget.context_bank_budget - total),
        }

    def _get_context_bank_block(self) -> tuple[str, int]:
        with self.inference_lock:
            items = list(self._context_bank.values())
        if not items:
            return "", 0
        header = "[CONTEXT BANK - ACTIVE UPLOADED FILES]\n"
        body = "\n".join(item.content for item in items)
        footer = "\n[END CONTEXT BANK]"
        total_tokens = (
            sum(item.token_count for item in items)
            + self.count_text_tokens(header + footer, add_bos=False)
        )
        return f"{header}{body}{footer}", total_tokens

    # --- Ephemeral Vision Frame Pruner ('V' Key) ---

    def prune_ephemeral_vision_frames(
        self,
        messages: list[dict[str, Any]],
        now: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        """
        Walks messages newest -> oldest:
        - Always preserves multimodal blocks in the active trailing turn.
        - Across historical turns keeps up to `max_active_vision_frames` within
          `vision_ttl_seconds` and `vision_frame_budget`; strips older image blocks
          while keeping text intact.
        """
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
        """Flattens strings, JSON strings, envelope dicts, or nested lists into a clean list[dict]."""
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
        tool_schemas: Optional[list] = None,
    ) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
        """
        1. Normalizes incoming message structures.
        2. Strips stale camera frames from past turns.
        3. Pins developer/system instructions + Context Bank.
        4. Prunes oldest (user, assistant) pairs so turn alternation never breaks.
        5. Clamps max_new_tokens so prompt + max_tokens never overflows n_ctx.
        """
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

        if tool_schemas:
            pinned_tokens += self.count_text_tokens(json.dumps(tool_schemas))

        desired_gen_tokens = max(32, int(requested_max_new_tokens))
        max_prompt_budget = effective_n_ctx - desired_gen_tokens - self.budget.safety_margin
        available_history_budget = max(512, max_prompt_budget - pinned_tokens)

        kept_turns_reversed: list[dict[str, Any]] = []
        used_history_tokens = 0

        idx = len(chat_turns) - 1
        if tool_schemas is not None:
            # Keep complete user turns. A result may never outlive its assistant call.
            while idx >= 0:
                end = idx + 1
                while idx > 0 and chat_turns[idx]["role"] != "user":
                    idx -= 1
                group = chat_turns[idx:end]
                cost = sum(self.count_message_tokens(m) for m in group)
                cost += sum(self.count_text_tokens(json.dumps(m["tool_calls"]))
                            for m in group if m.get("tool_calls"))
                if kept_turns_reversed and used_history_tokens + cost > available_history_budget:
                    break
                used_history_tokens += cost
                kept_turns_reversed.extend(reversed(group))
                idx -= 1
            if pinned_tokens + used_history_tokens + self.budget.safety_margin + 18 > effective_n_ctx:
                raise ValueError("Current tool turn exceeds the context window")
            idx = -1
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
                pair_tokens = self.count_message_tokens(curr_msg) + self.count_message_tokens(user_msg)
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

        # Gemma 4 guardrail: first non-developer/non-system turn must be 'user'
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

    def get_token_telemetry(self, messages: Any, requested_max_new_tokens: int = 512) -> dict[str, int]:
        """Pyro5 endpoint so the client UI can inspect exact token counts before/after calls."""
        _, _, telemetry = self.prepare_budgeted_payload(
            messages=messages, requested_max_new_tokens=requested_max_new_tokens,
        )
        return telemetry

    # =========================================================================
    # CORE INFERENCE & STREAMING ENDPOINTS
    # =========================================================================

    def inference(self, messages, max_new_tokens: int, debug: bool = False) -> str:
        resp = self.inference_and_get_response_object(messages, max_new_tokens, debug=debug)
        return self.get_text_content(resp)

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
            budgeted_messages, safe_max_tokens, _ = self.prepare_budgeted_payload(
                messages=messages, requested_max_new_tokens=max_new_tokens,
            )
            # The grammar alone doesn't tell the model what the fields mean: describe them.
            budgeted_messages = self._with_developer_note(budgeted_messages, self._EMOTE_FIELD_NOTE)
            payload = self._chat_payload(
                budgeted_messages,
                safe_max_tokens,
                slot_key="emote",
                temperature=float(temperature),
                top_p=float(top_p),
                stop=self.TARGET_STOPS,
                response_format={"type": "json_object", "schema": structured_emotion_output_schema},
                **self._CHAT_PENALTIES,
            )
            _response = self._complete(payload, stream=bool(stream))

            if debug and not stream:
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
            budgeted_messages, safe_max_tokens, _ = self.prepare_budgeted_payload(
                messages=messages, requested_max_new_tokens=max_new_tokens,
            )
            payload = self._chat_payload(
                budgeted_messages,
                safe_max_tokens,
                slot_key="chat",
                temperature=float(temperature),
                top_p=float(top_p),
                stop=self.TARGET_STOPS,
                **self._CHAT_PENALTIES,
            )
            _response = self._complete(payload, stream=bool(stream))

            if debug and not stream:
                printTotalRuntime(_i, "inference_and_get_response_object")
            return _response

        except Exception as e:
            traceback.print_exc()
            raise e

    def model_info(self) -> dict:
        """Identify the currently loaded weights, including after a runtime switch."""
        try:
            props = self.client.props()
        except (requests.RequestException, LlamaServerError, ValueError):
            props = {}
        name = props.get("model_path") or props.get("model")
        if not name:
            response = self.client.session.get(self.client._url("/v1/models"), timeout=10)
            self.client._raise_for(response)
            name = response.json()["data"][0]["id"]
        return {"model": Path(name).name, "n_ctx": self.get_effective_n_ctx()}

    def tool_stream(self, messages, tools, max_new_tokens=4096, temperature=0.3):
        """Forward llama.cpp deltas. Never publish a partial or truncated tool request."""
        prompt, limit, _ = self.prepare_budgeted_payload(
            messages, max_new_tokens, tool_schemas=tools or []
        )
        payload = self._chat_payload(
            prompt, limit, slot_key="chat", temperature=float(temperature),
            tools=tools or None, stream_options={"include_usage": True},
        )
        calls = {}
        usage = {"input": 0, "output": 0}
        finish = None
        stream = self.client.chat_stream(payload)
        try:
            for chunk in stream:
                if stats := chunk.get("usage"):
                    usage = {"input": int(stats.get("prompt_tokens") or 0),
                             "output": int(stats.get("completion_tokens") or 0)}
                if not chunk.get("choices"):
                    continue
                choice = chunk["choices"][0]
                finish = choice.get("finish_reason") or finish
                delta = choice.get("delta") or {}
                for key, kind in (("reasoning_content", "thought"), ("content", "text")):
                    if delta.get(key):
                        yield {"type": kind, "text": delta[key]}
                for pos, part in enumerate(delta.get("tool_calls") or []):
                    idx = int(part.get("index", pos))
                    call = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    fn = part.get("function") or {}
                    call["id"] = part.get("id") or call["id"]
                    call["name"] += fn.get("name") or ""
                    call["arguments"] += fn.get("arguments") or ""
        finally:
            stream.close()
        if not finish:
            raise RuntimeError("llama-server stream ended without a finish reason")
        if finish in ("tool_calls", "stop"):
            for idx, call in sorted(calls.items()):
                arguments = json.loads(call["arguments"] or "{}")
                if not isinstance(arguments, dict) or not call["name"]:
                    raise ValueError("Malformed tool call")
                yield {"type": "tool_call", "id": call["id"] or f"call_{idx}",
                       "name": call["name"], "arguments": arguments}
        yield {"type": "done", "usage": usage, "finish": finish}

    def stream_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = True,
        debug: bool = args.verbose,
    ) -> Generator[str, None, None]:
        """Streaming generator of text deltas, after token budgeting and history trimming."""
        budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
            messages=messages, requested_max_new_tokens=max_new_tokens,
        )

        if debug:
            print(
                f"[TOKEN MANAGER] Prompt: {telemetry['total_prompt_tokens']:,} / "
                f"{telemetry['n_ctx']:,} | Context Bank: {telemetry['context_bank_tokens']:,} | "
                f"Max New: {safe_max_tokens:,} | Dropped Msgs: {telemetry['messages_dropped']}"
            )

        payload = self._chat_payload(
            budgeted_messages,
            safe_max_tokens,
            slot_key="chat",
            temperature=float(temperature),
            top_p=float(top_p),
            stop=self.TARGET_STOPS,
            **self._CHAT_PENALTIES,
        )

        for chunk in self.client.chat_stream(payload):
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            text = delta.get("content")
            if text:
                yield text

    def _sentence_chunks(
        self, token_gen: Iterator[str], min_sentence_chars: int
    ) -> Generator[tuple[str, str], None, None]:
        """Yields ("token", delta) for every delta and ("sentence", text) at sentence boundaries."""
        buffer = ""
        for token_delta in token_gen:
            yield "token", token_delta
            buffer += token_delta

            parts = self._SENTENCE_SPLIT_RE.split(buffer)
            if len(parts) <= 1:
                continue

            assembled = ""
            for i, segment in enumerate(parts[:-1]):
                candidate = f"{assembled} {segment}".strip() if assembled else segment.strip()
                last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""

                ends = True
                if last_word in self._ABBREVIATIONS:
                    following = " ".join(parts[i + 1:])
                    ends = self._abbreviation_ends_sentence(last_word, following, complete=False)
                if len(candidate) < min_sentence_chars or not ends:   # None (wait) keeps it, the next token decides
                    assembled = candidate
                else:
                    yield "sentence", candidate
                    assembled = ""

            tail = parts[-1]
            buffer = f"{assembled} {tail}".lstrip() if assembled else tail

        # The end of the stream: decide the remaining boundaries with all the text known.
        parts = [p for p in self._SENTENCE_SPLIT_RE.split(buffer.strip()) if p]
        assembled = ""
        for i, segment in enumerate(parts):
            candidate = f"{assembled} {segment}".strip() if assembled else segment.strip()
            if i == len(parts) - 1:
                if candidate:
                    yield "sentence", candidate
                break
            last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""
            ends = (self._abbreviation_ends_sentence(last_word, " ".join(parts[i + 1:]), complete=True)
                    if last_word in self._ABBREVIATIONS else True)
            if len(candidate) < min_sentence_chars or not ends:
                assembled = candidate
            else:
                yield "sentence", candidate
                assembled = ""

    def stream_sentence_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        min_sentence_chars: int = 18,
        debug: bool = args.verbose,
    ) -> Generator[str, None, None]:
        """Yields complete sentences as soon as boundary punctuation is detected (for TTS)."""
        token_gen = self.stream_inference(
            messages=messages, max_new_tokens=max_new_tokens,
            temperature=temperature, top_p=top_p, stream=True, debug=debug,
        )
        for kind, text in self._sentence_chunks(token_gen, min_sentence_chars):
            if kind == "sentence":
                yield text

    def stream_dual_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        min_sentence_chars: int = 18,
        debug: bool = args.verbose,
    ) -> Generator[dict[str, str], None, None]:
        """
        Yields BOTH:
        - {"type": "token", "text": delta}     immediately for the UI console
        - {"type": "sentence", "text": ...}    on sentence boundaries for TTS
        """
        token_gen = self.stream_inference(
            messages=messages, max_new_tokens=max_new_tokens,
            temperature=temperature, top_p=top_p, stream=True, debug=debug,
        )
        for kind, text in self._sentence_chunks(token_gen, min_sentence_chars):
            yield {"type": kind, "text": text}

    # =========================================================================
    # MULTIMODAL ENDPOINTS (IMAGE, VIDEO MJPEG, & AUDIO)
    # =========================================================================

    def _require_vision(self, what: str):
        if not self.supports_vision:
            raise RuntimeError(f"Cannot call {what}: llama-server was not started with --mmproj (no vision support).")

    def _require_audio(self, what: str):
        if not self.supports_audio:
            raise RuntimeError(f"Cannot call {what}: llama-server's loaded mmproj has no audio support.")

    @staticmethod
    def _jpeg_frames_from_mjpeg(motion_jpeg: bytes, max_frames: int) -> list[bytes]:
        raw_splits = motion_jpeg.split(b"\xff\xd8")
        frames: list[bytes] = [b"\xff\xd8" + part for part in raw_splits[1:] if part]
        if not frames:
            raise ValueError("No valid JPEG SOI markers (0xFFD8) found in motion_jpeg payload.")
        if len(frames) > max_frames:
            step = len(frames) / max_frames
            return [frames[int(i * step)] for i in range(max_frames)]
        return frames

    @staticmethod
    def _jpeg_parts(frames: list[bytes]) -> list[dict]:
        return [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(f).decode('ascii')}"}}
            for f in frames
        ]

    def image_inference(self, prompt: str, image_bytes: bytes):
        self._require_vision("image_inference")
        try:
            actual_bytes = unwrap_pyro_bytes(image_bytes)

            if actual_bytes.startswith(b"\xff\xd8\xff"):
                detected_format = "jpeg"
            elif actual_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                detected_format = "png"
            elif actual_bytes.startswith(b"RIFF") and actual_bytes[8:12] == b"WEBP":
                detected_format = "webp"
            else:
                from PIL import Image  # lazy: only for unusual formats

                with Image.open(BytesIO(actual_bytes)) as img:
                    detected_format = img.format.lower() if img.format else "jpeg"

            base64_image = base64.b64encode(actual_bytes).decode("ascii")
            image_data_url = f"data:image/{detected_format};base64,{base64_image}"
            sync_prompt = f"<image>\nContext: The user provided this image file.\nInstruction: {prompt}"

            payload = self._chat_payload(
                [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": sync_prompt},
                            {"type": "image_url", "image_url": {"url": image_data_url}},
                        ],
                    }
                ],
                512,
                slot_key="vision",
                temperature=0.25,
                **self._MEDIA_PENALTIES,
            )
            return self._complete(payload)

        except Exception as e:
            print(f'PROMPT:"{prompt}" [!!! SERVER CRASH DETECTED IN IMAGE INFERENCE !!!]')
            traceback.print_exc()
            raise e

    def video_inference_payload(self, payload: list, motion_jpeg: bytes = None, max_frames: int = 8) -> dict:
        self._require_vision("video_inference_payload")
        t_start = time.time()
        motion_jpeg = unwrap_pyro_bytes(motion_jpeg)
        if not motion_jpeg:
            raise ValueError("motion_jpeg payload is empty.")

        try:
            if isinstance(payload, str):
                payload = json.loads(payload)

            sampled_frames = self._jpeg_frames_from_mjpeg(motion_jpeg, max_frames)
            content_payload: list[dict] = [
                {"type": "text", "text": "Context: Video stream feed from within the operating framework."}
            ] + self._jpeg_parts(sampled_frames)

            max_tokens = getattr(self, "max_output_tokens", 150)

            messages_payload = list(payload)
            messages_payload.append({"role": "user", "content": content_payload, "_timestamp": t_start})

            budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                messages=messages_payload,
                requested_max_new_tokens=max_tokens,
                apply_vision_pruning=True,
            )
            req = self._chat_payload(
                budgeted_messages, safe_max_tokens, slot_key="vision",
                temperature=0.2, **self._MEDIA_PENALTIES,
            )
            response = self._complete(req)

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

    def video_inference(self, prompt: str, motion_jpeg: bytes = None, max_frames: int = 8) -> dict:
        self._require_vision("video_inference")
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
            sampled_frames = self._jpeg_frames_from_mjpeg(motion_jpeg, max_frames)
            content_payload: list[dict] = [
                {
                    "type": "text",
                    "text": f"Context: Video stream feed from within the operating framework.\nInstruction: {prompt}",
                }
            ] + self._jpeg_parts(sampled_frames)

            max_tokens = getattr(self, "max_output_tokens", 128)
            req = self._chat_payload(
                [{"role": "user", "content": content_payload}], max_tokens, slot_key="vision",
                temperature=0.2, **self._MEDIA_PENALTIES,
            )
            response = self._complete(req)

            if args.verbose:
                print(f">>> [VIDEO_INFERENCE] Completed ({len(sampled_frames)} frames) in {time.time() - t_start:.2f}s")
            return response

        except Exception as ex:
            tb = traceback.format_exc()
            if args.verbose:
                print(f"[VIDEO_INFERENCE ERROR]: {ex}\n{tb}", file=sys.stderr, flush=True)
            raise RuntimeError(f"Pyro5 video_inference failed: {ex}") from ex

    video_inference_v2 = video_inference

    @staticmethod
    def _audio_data_uri(source_bytes, sample_rate, dtype, shape) -> str:
        raw_bytes = unwrap_pyro_bytes(source_bytes)
        raw_array = numpy.frombuffer(raw_bytes, dtype=dtype).reshape(shape)
        wav_bytes = pcm16_wav_bytes_in_memory(raw_array, int(sample_rate))
        return f"data:audio/wav;base64,{base64.b64encode(wav_bytes).decode('ascii')}"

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
        self._require_audio("audio_inference")
        try:
            audio_uri = self._audio_data_uri(
                source_numpy_ndarray_to_bytes, sample_rate,
                source_numpy_ndarray_dtype, source_numpy_ndarray_shape,
            )
            # image_url data:audio/* parts are converted to input_audio in _to_server_messages.
            # Order matters: with the audio before the question and no system line, Gemma 4 12B ignored the sound and
            # answered the text alone (0 of 3; 2026-12-01, g7e). A guide line and the question first: 3 of 3.
            instruction_messages = [
                {"role": "developer", "content": self._AUDIO_GUIDE},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": audio_uri}},
                    ],
                },
            ]
            payload = self._chat_payload(
                instruction_messages, max_new_tokens, slot_key="audio",
                temperature=temperature, **self._MEDIA_PENALTIES,
            )
            return self._complete(payload)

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
        self._require_audio("audio_input_inference")
        try:
            audio_uri = self._audio_data_uri(
                source_numpy_ndarray_to_bytes, sample_rate,
                source_numpy_ndarray_dtype, source_numpy_ndarray_shape,
            )
            local_messages = self._normalize_messages_list(messages) if messages else []
            local_messages.append(
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": audio_uri}}],
                    "_timestamp": time.time(),
                }
            )

            budgeted_messages, safe_max_tokens, _ = self.prepare_budgeted_payload(
                messages=local_messages,
                requested_max_new_tokens=max_new_tokens,
                apply_vision_pruning=True,
            )
            payload = self._chat_payload(
                budgeted_messages, safe_max_tokens, slot_key="audio",
                temperature=0.1, **self._CHAT_PENALTIES,
            )
            response = self._complete(payload)

            if return_full_response:
                return response
            if isinstance(response, dict) and "choices" in response:
                return self.get_text_content(response)
            return str(response).strip()

        except Exception as e:
            print("!!! SERVER CRASH DETECTED IN AUDIO INPUT INFERENCE !!!")
            traceback.print_exc()
            raise e

    # =========================================================================
    # DEDICATED DYNAMIC TOOLING / FUNCTION CALLING ENGINE
    # =========================================================================

    def _load_ai_function_lib(self, lib_dir: str = "/python/ai_function_lib", force_reload: bool = False) -> dict[str, Any]:
        """Lazily scans lib_dir, extracts signatures & docstrings, and caches callables."""
        cache_attr = "_cached_tool_registries"
        if not hasattr(self, cache_attr) or getattr(self, cache_attr) is None:
            setattr(self, cache_attr, {})

        registries: dict[str, dict[str, Any]] = getattr(self, cache_attr)
        if not force_reload and lib_dir in registries:
            return registries[lib_dir]

        type_map: dict[str, str] = {
            "str": "string", "int": "integer", "float": "number",
            "bool": "boolean", "list": "array", "dict": "object",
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
            print(f"[FUNCTION_INFERENCE] Loaded {len(canonical_names)} tools from {lib_dir}: {canonical_names}")
        return registry_entry

    @staticmethod
    def _routing_prompt(manifest: list) -> str:
        return (
            "You are a function-calling router with access to the following Python functions:\n"
            f"{json.dumps(manifest, indent=2)}\n\n"
            "Analyze the user's request:\n"
            "1. If a function in the list can fulfill the request, set 'call_function' to true, "
            "set 'function_name' to the exact 'filename.function' name, and populate 'arguments' with the required key-value pairs.\n"
            "2. If no function applies, set 'call_function' to false, set 'function_name' to 'none', "
            "and provide your response in 'direct_reply'."
        )

    @staticmethod
    def _router_schema(canonical_names: list, all_arg_properties: dict) -> dict:
        return {
            "type": "object",
            "properties": {
                "call_function": {"type": "boolean"},
                "function_name": {"type": "string", "enum": canonical_names + ["none"]},
                "arguments": {"type": "object", "properties": all_arg_properties},
                "direct_reply": {"type": "string"},
            },
            "required": ["call_function", "function_name", "arguments"],
        }

    def _route(self, router_messages, canonical_names, all_arg_properties, max_new_tokens, temperature, apply_vision_pruning):
        """Pass 1: grammar-constrained, zero-penalty routing call. Returns (decision, raw_text)."""
        budgeted, safe_max, _ = self.prepare_budgeted_payload(
            messages=router_messages,
            requested_max_new_tokens=max_new_tokens,
            apply_vision_pruning=apply_vision_pruning,
        )
        payload = self._chat_payload(
            budgeted,
            safe_max,
            slot_key="router",
            temperature=float(temperature),
            top_p=0.95,
            stop=self.TARGET_STOPS,
            response_format={
                "type": "json_object",
                "schema": self._router_schema(canonical_names, all_arg_properties),
            },
            **self._NO_PENALTIES,
        )
        raw_decision = self.get_text_content(self._complete(payload))
        try:
            decision = json.loads(raw_decision)
            if not isinstance(decision, dict):
                raise ValueError(f"router returned {type(decision).__name__}, not an object")
        except ValueError as e:  # json.JSONDecodeError is a ValueError
            # Never fail the user's turn on a bad routing pass: answer without a tool instead.
            print(f"[FUNCTION_INFERENCE WARNING] unusable router output ({e}): {raw_decision[:200]!r}", flush=True)
            decision = {"call_function": False, "function_name": "none", "arguments": {}}
        return decision, raw_decision

    def _direct_reply(self, decision: dict, messages, max_new_tokens: int, debug: bool) -> str:
        """The router's direct_reply, or a normal chat reply when the router left it out."""
        reply = decision.get("direct_reply")
        if isinstance(reply, str) and reply.strip():
            return reply.strip()
        response = self.inference_and_get_response_object(messages, max_new_tokens=max_new_tokens, debug=debug)
        return self.get_text_content(response)

    @staticmethod
    def _execute_tool(callables: dict, target_fn_name: str, raw_args: dict, lib_dir: str):
        target_fn = callables.get(target_fn_name)
        if not target_fn:
            raise KeyError(f"Function '{target_fn_name}' is not registered in {lib_dir}.")
        sig = inspect.signature(target_fn)
        bound_kwargs = {k: v for k, v in (raw_args or {}).items() if k in sig.parameters}
        try:
            return bound_kwargs, target_fn(**bound_kwargs), "success"
        except Exception as fn_err:
            return bound_kwargs, f"{type(fn_err).__name__}: {fn_err}", "error"

    @staticmethod
    def _synthesis_messages(base_messages, target_fn_name, bound_kwargs, fn_result, exec_status):
        return base_messages + [
            {"role": "assistant", "content": f"Executed `{target_fn_name}({json.dumps(bound_kwargs)})`."},
            {
                "role": "user",
                "content": (
                    f"Execution result ({exec_status}):\n"
                    f"{json.dumps(fn_result, default=str)}\n\n"
                    "Summarize or answer the user's request based on this output."
                ),
            },
        ]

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
        """Tool/function calling against the ai_function_lib directory."""
        try:
            registry = self._load_ai_function_lib(lib_dir=lib_dir, force_reload=reload_tools)
            normalized_messages = self._normalize_messages_list(messages)

            router_messages = [
                {"role": "developer", "content": self._routing_prompt(registry["manifest"])}
            ] + normalized_messages

            _i = time.time()
            decision, raw_decision = self._route(
                router_messages, registry["canonical_names"], registry["all_arg_properties"],
                max_new_tokens, temperature, apply_vision_pruning=True,
            )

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
                    "response": self._direct_reply(decision, normalized_messages, max_new_tokens, debug),
                }

            target_fn_name = decision["function_name"]
            bound_kwargs, fn_result, exec_status = self._execute_tool(
                registry["callables"], target_fn_name, decision.get("arguments"), lib_dir
            )

            if not synthesize_response:
                return {
                    "called": True,
                    "status": exec_status,
                    "function_name": target_fn_name,
                    "arguments": bound_kwargs,
                    "result": fn_result,
                    "response": None,
                }

            model_response = self.inference_and_get_response_object(
                self._synthesis_messages(normalized_messages, target_fn_name, bound_kwargs, fn_result, exec_status),
                max_new_tokens=max_new_tokens,
                debug=debug,
            )

            return {
                "called": True,
                "status": exec_status,
                "function_name": target_fn_name,
                "arguments": bound_kwargs,
                "result": fn_result,
                "response": self.get_text_content(model_response),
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
        Tool/function calling that accepts str, JSON str, single message dict,
        envelope dict {"messages": [...]}, or list[dict] (incl. multi-developer payloads).
        """
        try:
            registry = self._load_ai_function_lib(lib_dir=lib_dir, force_reload=reload_tools)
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
                    dev_blocks.append(msg["content"] if isinstance(msg["content"], str) else json.dumps(msg["content"]))
                else:
                    conv_turns.append(msg)

            if not conv_turns and dev_blocks:
                conv_turns.append({"role": "user", "content": dev_blocks.pop()})
            elif conv_turns and conv_turns[-1]["role"] != "user":
                conv_turns.append({"role": "user", "content": "Please proceed with the above context."})

            normalized_messages: list[dict] = []
            if dev_blocks:
                normalized_messages.append({"role": "developer", "content": "\n\n".join(dev_blocks)})
            normalized_messages.extend(conv_turns)

            combined_dev_prompt = self._routing_prompt(registry["manifest"]) + (
                "\n\n--- SESSION CONTEXT ---\n" + "\n\n".join(dev_blocks) if dev_blocks else ""
            )

            router_conv_turns: list[dict] = []
            for turn in conv_turns:
                c = turn["content"]
                if isinstance(c, list):
                    text_parts = [p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text"]
                    c = "\n".join(text_parts) if text_parts else json.dumps(c)
                router_conv_turns.append({"role": turn["role"], "content": str(c)})

            router_messages = [{"role": "developer", "content": combined_dev_prompt}] + router_conv_turns

            _i = time.time()
            decision, raw_decision = self._route(
                router_messages, registry["canonical_names"], registry["all_arg_properties"],
                max_new_tokens, temperature, apply_vision_pruning=False,
            )
            if debug:
                printTotalRuntime(_i, "multi_inference [router pass]")

            if not decision.get("call_function") or decision.get("function_name") == "none":
                return {
                    "choices": [
                        {"message": {"role": "assistant",
                                     "content": self._direct_reply(decision, normalized_messages, max_new_tokens, debug)}}
                    ]
                }

            target_fn_name = decision["function_name"]
            bound_kwargs, fn_result, exec_status = self._execute_tool(
                registry["callables"], target_fn_name, decision.get("arguments"), lib_dir
            )

            response = self.inference_and_get_response_object(
                self._synthesis_messages(normalized_messages, target_fn_name, bound_kwargs, fn_result, exec_status),
                max_new_tokens=max_new_tokens,
                debug=debug,
            )
            return response["choices"][0]["message"]

        except Exception as e:
            print(f"\n[SERVER ERROR in multi_inference]: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            raise e

    def close(self):
        """Closes the HTTP session. The llama-server process itself is left running."""
        if not getattr(self, "_model_closed", False):
            self._model_closed = True
            client = getattr(self, "client", None)
            if client is not None:
                client.close()


class InitConfig:
    @staticmethod
    def build(json_config_path: str) -> "InitConfig":
        with open(json_config_path, "r") as conf:
            return InitConfig(**json.loads(conf.read()))

    def __init__(
        self,
        instruction_path=None,
        port=None,
        server_name=None,
        llama_server_url=None,
        llama_server_api_key=None,
        slot_map=None,
        developer_role="system",
        chat_template_kwargs=None,
        request_timeout=600,
        startup_timeout=900,
        gguf_file=None,     # legacy keys: accepted so old configs still load
        mmproj_file=None,
        threads=None,
        host="0.0.0.0",
        **extra,
    ):
        self.instruction_path = instruction_path
        self.port = port
        self.server_name = server_name
        self.llama_server_url = llama_server_url
        self.llama_server_api_key = llama_server_api_key or os.environ.get("LLAMA_SERVER_API_KEY")
        self.slot_map = slot_map
        self.developer_role = developer_role
        self.chat_template_kwargs = chat_template_kwargs
        self.request_timeout = request_timeout
        self.startup_timeout = startup_timeout
        self.gguf_file = gguf_file
        self.mmproj_file = mmproj_file
        self.threads = threads
        self.host = host
        self.extra = extra

    def make_server(self, verbose: bool = False) -> Gemma4Server:
        return Gemma4Server(
            self.gguf_file,
            self.mmproj_file,
            verbose=verbose,
            threads=self.threads,
            server_url=self.llama_server_url,
            api_key=self.llama_server_api_key,
            slot_map=self.slot_map,
            developer_role=self.developer_role,
            chat_template_kwargs=self.chat_template_kwargs,
            request_timeout=self.request_timeout,
            startup_timeout=self.startup_timeout,
        )


if __name__ == "__main__":
    clear_console()
    if args.override_ctx > 0:
        print(f"context_window_size = {args.override_ctx}")

    _config: InitConfig = InitConfig.build(args.config_json_filepath)
    model = _config.make_server(verbose=args.verbose)
    print("[SUCCESS] llama-server backend connected.")

    with open(_config.instruction_path, "r") as f:
        system_instructions: str = f.read().strip().replace("@_max_new_tokens", str(args.max_new_tokens))

    init_prompts: list[str] = ["State Your full designation, the time and date please."]
    init_questions = Path("/python/configs/init.questions.lst")
    if init_questions.is_file():
        init_prompts.extend(init_questions.read_text().splitlines())

    for init_prompt in init_prompts:
        if not init_prompt.strip():
            continue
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

