#!/python/.venv/bin/python
"""
Modern google-genai (v3.6+) AI Studio Service for Project Void.

Supports:
  - Stateful Interactions API (`client.interactions.create`) with thinking_level,
    built-in tools (`google_search`), remote HTTPS `mcp_server`, local loopback
    MCP chat connectors (`mq-conversation-hub` / `void-chat`), optional local
    shell tools (`aiStudio_shell_service`), and `/python/ai_function_lib` tools.
  - Native Models API (`client.models.generate_content` / `generate_content_stream`)
    for multimodal image, MJPEG video, audio, and structured JSON/emotion calls.
  - Backward-compatible Pyro5 `AIStudioGemmaServer` contract and `aistudio_runner`
    exports without import-time CLI crashes.
"""

from __future__ import annotations

import argparse
import atexit
import base64
from contextlib import ExitStack, contextmanager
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
import struct
import sys
import threading
import time
from typing import Any, Callable, Generator, Optional, get_type_hints
import urllib.request

try:
    from _shell import mkdir
except ImportError:
    def mkdir(path: str) -> None:
        Path(path).mkdir(parents=True, exist_ok=True)

if __package__:
    from .local_mcp_client import LocalMCPClient
else:
    from local_mcp_client import LocalMCPClient

import colorama
from google import genai
from google.genai import types as genai_types
import numpy
from PIL import Image
import Pyro5.api
import soundfile

Pyro5.config.DETAILED_TRACEBACK = True
faulthandler.enable()

LOGICAL_CORES_INT: int = os.cpu_count() or 4
PHYSICAL_CORES_INT: int = LOGICAL_CORES_INT
PHYSICAL_CORES_STR: str = str(PHYSICAL_CORES_INT)
MAX_N_CTX_SIZE: int = 128_000
DEFAULT_MODEL: str = "gemini-4-neon"
ENV_PROFILE_PATH: str = "/etc/profile.d/ajmobile_env.sh"

DEFAULT_MCP_CHAT_HOST: str = "127.0.0.1"
DEFAULT_MCP_CHAT_PORT: int = 18766
DEFAULT_MCP_CHAT_PATH: str = "/mcp"

_init_time = time.time()
_ACTIVE_SERVER_INSTANCE: Optional["AIStudioGemmaServer"] = None


def build_loopback_mcp_url(
    host: str = DEFAULT_MCP_CHAT_HOST,
    port: int = DEFAULT_MCP_CHAT_PORT,
    path: str = DEFAULT_MCP_CHAT_PATH,
) -> str:
    clean_path = path if path.startswith("/") else f"/{path}"
    return f"http://{host}:{port}{clean_path}"


# =============================================================================
# ENVIRONMENT & API KEY RESOLUTION
# =============================================================================
def _load_host_env_profile(profile_path: str = ENV_PROFILE_PATH) -> None:
    """Loads exported variables from /etc/profile.d/ajmobile_env.sh if unset."""
    try:
        p = Path(profile_path)
        if not p.is_file():
            return
        export_re = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = export_re.match(stripped)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            os.environ.setdefault(key, val)
    except Exception:
        pass


_load_host_env_profile()


def resolve_api_key(explicit_key: Optional[str] = None) -> str:
    """
    Resolve a Google AI Studio / Gemini API key in priority order:
      1. Explicit key string or env var name passed to constructor / -k
      2. AI_STUDIO_KEY -> GEMINI_API_KEY -> GEMINI_KEY -> AI_STUDIO_API_KEY -> GOOGLE_API_KEY
    """
    if explicit_key:
        cleaned = explicit_key.strip()
        if cleaned in os.environ and os.environ[cleaned].strip():
            return os.environ[cleaned].strip()
        return cleaned

    for env_name in (
        "AI_STUDIO_KEY",
        "GEMINI_API_KEY",
        "GEMINI_KEY",
        "AI_STUDIO_API_KEY",
        "GOOGLE_API_KEY",
    ):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    return ""


# =============================================================================
# IMPORT-SAFE CLI PARSER (Preserves `from aiStudio_service import *` + `args`)
# =============================================================================
def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Google GenAI Service (Gemini 4 Neon / Hydrogen / Gemma + MCP)"
    )
    p.add_argument(
        "-m", "--model", type=str, default=os.environ.get("GEMINI_MODEL", DEFAULT_MODEL),
        help="Gemini/Gemma model ID (default: gemini-4-neon)",
    )
    p.add_argument("-q", "--question", type=str, default="", help="One-shot prompt")
    p.add_argument("-i", "--instruction_path", type=str, default=None, help="System instruction file path")
    p.add_argument("-k", "--key", "--api_key", dest="key", type=str, default=None, help="API key or env var name")
    p.add_argument("--thinking", type=str, default="high", choices=("minimal", "low", "medium", "high", "xhigh"))
    p.add_argument("--override_ctx", type=int, default=0)
    p.add_argument("--max_new_tokens", type=int, default=4096)
    p.add_argument("--verbose", action="store_true", default=False)
    p.add_argument("--ai_function_lib", type=str, default="/python/ai_function_lib")
    p.add_argument("--load_tools", action="store_true", default=False, help="Load /python/ai_function_lib tools")
    p.add_argument("--shell_tools", action="store_true", default=False, help="Mount local shell tools from aiStudio_shell_service")
    p.add_argument("--shell_root", type=str, default="/python", help="Workspace jail root when --shell_tools is enabled")
    p.add_argument("--mcp_chat_url", type=str, default="", help="Loopback MCP chat endpoint URL")
    p.add_argument("--mcp_chat_port", type=int, default=0, help="Shorthand loopback MCP chat port (e.g. 18766 or 8010)")
    p.add_argument("--mcp_chat_path", type=str, default="/mcp", help="Path on loopback MCP chat server (e.g. /mcp or /mcp/<name>)")
    p.add_argument("--mcp_participant", type=str, default=os.environ.get("MQ_HUB_PARTICIPANT", "ai-studio"))
    p.add_argument("--remote_mcp_url", type=str, default=os.environ.get("VOID_REMOTE_MCP_URL", ""))
    p.add_argument("--google_search", action="store_true", default=False, help="Enable built-in google_search tool")
    p.add_argument("--interactive", action="store_true", default=False, help="Run interactive multi-turn CLI loop")
    return p


def _parse_import_safe_args() -> argparse.Namespace:
    """Parse known flags without exiting when imported by other scripts/services."""
    parser = build_arg_parser()
    if __name__ == "__main__":
        return parser.parse_args()
    known, _ = parser.parse_known_args()
    return known


args = _parse_import_safe_args()


# =============================================================================
# LIFECYCLE & RUNTIME HELPERS
# =============================================================================
def _cleanup_active_server() -> None:
    global _ACTIVE_SERVER_INSTANCE
    if _ACTIVE_SERVER_INSTANCE is not None:
        try:
            _ACTIVE_SERVER_INSTANCE.close()
        except Exception:
            pass


atexit.register(_cleanup_active_server)


def getruntime_min_sec(start: float) -> tuple[float, float]:
    return divmod((time.time() - start), 60)


def getTotalRuntime(start: float, _message: Optional[str] = None) -> str:
    minutes, seconds = divmod((time.time() - start), 60)
    if _message:
        return f"{_message} completed in {int(minutes)} minutes, {seconds:.2f} seconds"
    return f"{int(minutes)} minutes and {seconds:.2f} seconds"


def printTotalRuntime(start: float, _message: Optional[str] = None) -> None:
    print(getTotalRuntime(start, _message))


def print_runtime(start: float, _message: str) -> None:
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


def clear_console() -> None:
    os.system("clear")


def llm_timestamp(text: str) -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')} {text}"


def unwrap_pyro_bytes(payload: Any) -> bytes:
    """Unwrap Pyro5/Serpent base64 dictionaries into raw bytes in-memory."""
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    if isinstance(payload, dict) and "data" in payload:
        data = payload["data"]
        return base64.b64decode(data) if isinstance(data, str) else bytes(data)
    import serpent
    return serpent.tobytes(payload)


def pcm16_wav_bytes_in_memory(audio_array: numpy.ndarray, sample_rate: int) -> bytes:
    """Zero-dependency in-memory PCM_16 WAV encoder."""
    arr = numpy.asarray(audio_array)
    if arr.ndim > 1 and arr.shape[0] < arr.shape[1]:
        arr = arr.T
    channels = 1 if arr.ndim == 1 else arr.shape[1]
    if numpy.issubdtype(arr.dtype, numpy.floating):
        pcm16 = (numpy.clip(arr, -1.0, 1.0) * 32767.0).astype(numpy.int16)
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


@dataclass
class TokenBudgetConfig:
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
    filename: str
    content: str
    token_count: int
    added_at: float = field(default_factory=time.time)


class MediaServer:
    _tmp_media_dir = "/tmp/_tmp_media_dir"

    @staticmethod
    def process_incomming_wav(audio_payload: dict[str, Any], sample_rate: int) -> str:
        raw_bytes = unwrap_pyro_bytes(audio_payload["bytes"])
        audio_array = numpy.frombuffer(raw_bytes, dtype=audio_payload["dtype"]).reshape(
            audio_payload["shape"]
        )
        return MediaServer.save_wav(audio_array, sample_rate)

    @staticmethod
    def save_wav(audio_array: numpy.ndarray, sample_rate: int) -> str:
        if audio_array.ndim > 1:
            audio_array = audio_array.T
        Path(MediaServer._tmp_media_dir).mkdir(parents=True, exist_ok=True)
        seed = str(time.time() * random.randint(1, 10)).replace(".", "-")
        out_path = f"{MediaServer._tmp_media_dir}/user_input-{seed}.wav"
        soundfile.write(out_path, audio_array, sample_rate)
        return out_path

    @staticmethod
    def get_num_channels(audio_array: numpy.ndarray) -> int:
        if audio_array.ndim == 1:
            return 1
        if audio_array.ndim == 2:
            return min(audio_array.shape)
        raise ValueError(f"Unexpected audio array dimensions: {audio_array.ndim}")


# =============================================================================
# LOCAL LOOPBACK MCP CLIENT & NATIVE TOOL REGISTRY
# =============================================================================
class ToolRegistry:
    """
    Unified Interactions API tool registry combining:
      - Built-in Gemini tools (`google_search`, `code_execution`)
      - Remote HTTPS MCP servers (`type: "mcp_server"`)
      - Local loopback MCP connectors bridged into `type: "function"`
      - In-process shell tools (`aiStudio_shell_service`)
      - Dynamic Python functions from `/python/ai_function_lib`
    """

    _PY_TO_JSON_TYPE: dict[str, str] = {
        "str": "string",
        "int": "integer",
        "float": "number",
        "bool": "boolean",
        "list": "array",
        "dict": "object",
    }

    def __init__(self) -> None:
        self._declarations: dict[str, dict[str, Any]] = {}
        self._builtins: list[dict[str, Any]] = []
        self._remote_mcps: dict[str, dict[str, Any]] = {}
        self._handlers: dict[str, Callable[[dict[str, Any]], str]] = {}

    @property
    def declarations(self) -> list[dict[str, Any]]:
        return (
            list(self._builtins)
            + list(self._remote_mcps.values())
            + list(self._declarations.values())
        )

    @property
    def tool_names(self) -> list[str]:
        return list(self._declarations.keys())

    def add_builtin(self, tool_type: str) -> None:
        entry = {"type": tool_type}
        if entry not in self._builtins:
            self._builtins.append(entry)

    def add_remote_mcp(
        self,
        name: str,
        url: str,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        decl: dict[str, Any] = {"type": "mcp_server", "name": name, "url": url}
        if headers:
            decl["headers"] = headers
        self._remote_mcps[name] = decl

    def add_function(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any],
        handler: Callable[[dict[str, Any]], Any],
    ) -> None:
        self._declarations[name] = {
            "type": "function",
            "name": name,
            "description": description,
            "parameters": parameters,
        }

        def _wrapped(arguments: dict[str, Any]) -> str:
            res = handler(arguments)
            return res if isinstance(res, str) else json.dumps(res, default=str)

        self._handlers[name] = _wrapped

    def mount_local_mcp(
        self,
        mcp_client: LocalMCPClient,
        prefix: Optional[str] = None,
    ) -> list[str]:
        mounted: list[str] = []
        pfx = f"{prefix or mcp_client.name}__"
        for tool in mcp_client.list_tools():
            raw_name = tool["name"]
            exposed_name = f"{pfx}{raw_name}"
            schema = tool.get("inputSchema") or {"type": "object", "properties": {}}
            self.add_function(
                name=exposed_name,
                description=f"[{mcp_client.name}] {tool.get('description', raw_name)}",
                parameters=schema,
                handler=lambda a, _c=mcp_client, _n=raw_name: _c.call_tool(_n, a),
            )
            mounted.append(exposed_name)
        return mounted

    def load_ai_function_lib(
        self,
        lib_dir: str = "/python/ai_function_lib",
    ) -> list[str]:
        """Discover Python functions in lib_dir and register them as native Gemini tools."""
        loaded: list[str] = []
        lib_path = Path(lib_dir)
        if not lib_path.is_dir():
            return loaded

        for extra in (str(lib_path), "/python/custom_libs"):
            if extra not in sys.path:
                sys.path.insert(0, extra)

        ignored = {"is_included"}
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
            except Exception as exc:
                print(f"[ToolRegistry WARNING] Failed loading {py_file}: {exc}", file=sys.stderr)
                continue

            for func_name, func in inspect.getmembers(module, inspect.isfunction):
                if func.__module__ != module_name or func_name.startswith("_") or func_name in ignored:
                    continue

                tool_name = f"{module_name}__{func_name}"
                sig = inspect.signature(func)
                doc = inspect.getdoc(func) or f"Executes {module_name}.{func_name}"
                try:
                    hints = get_type_hints(func)
                except Exception:
                    hints = {}

                props: dict[str, Any] = {}
                required: list[str] = []
                for p_name, param in sig.parameters.items():
                    if p_name in ("self", "cls"):
                        continue
                    hint = hints.get(p_name, str)
                    origin = getattr(hint, "__origin__", hint)
                    origin_name = getattr(origin, "__name__", str(origin)).lower()
                    props[p_name] = {"type": self._PY_TO_JSON_TYPE.get(origin_name, "string")}
                    if param.default is inspect.Parameter.empty:
                        required.append(p_name)

                schema: dict[str, Any] = {"type": "object", "properties": props}
                if required:
                    schema["required"] = required

                def _make_caller(_fn=func, _sig=sig):
                    def _call(arguments: dict[str, Any]) -> Any:
                        bound = {k: v for k, v in (arguments or {}).items() if k in _sig.parameters}
                        return _fn(**bound)
                    return _call

                self.add_function(
                    name=tool_name,
                    description=doc,
                    parameters=schema,
                    handler=_make_caller(),
                )
                loaded.append(tool_name)
        return loaded

    def execute(self, name: str, arguments: Optional[dict[str, Any]] = None) -> tuple[str, bool]:
        fn = self._handlers.get(name)
        if not fn:
            return f"Unknown local tool: {name}", True
        try:
            return fn(arguments or {}), False
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}", True


# =============================================================================
# NATIVE GOOGLE-GENAI ADAPTER (Models API + Interactions API)
# =============================================================================
class GenAICloudAdapter:
    """
    Pure `google-genai` SDK adapter supporting both:
      - `client.models.generate_content` / `generate_content_stream`
      - `client.interactions.create` (stateful turns, thinking, native tools & MCP)
    """

    _TOKEN_SPLIT_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        api_key: Optional[str] = None,
        n_ctx: int = MAX_N_CTX_SIZE,
        vertexai: bool = False,
        verbose: bool = False,
    ):
        self.model_name = self._normalize_model_id(model_name)
        self.api_key = resolve_api_key(api_key)
        if not self.api_key:
            raise ValueError(
                "No Google API key found. Set AI_STUDIO_KEY or GEMINI_API_KEY, or pass -k."
            )
        self._n_ctx = int(n_ctx) if n_ctx and n_ctx > 0 else MAX_N_CTX_SIZE
        self.vertexai = vertexai
        self.verbose = verbose
        self._closed = False

        client_kwargs: dict[str, Any] = {"api_key": self.api_key}
        if vertexai:
            client_kwargs["vertexai"] = True
        self.client = genai.Client(**client_kwargs)

    @staticmethod
    def _normalize_model_id(raw_model: Optional[str]) -> str:
        if not raw_model:
            return DEFAULT_MODEL
        cleaned = raw_model.strip()
        if cleaned.endswith(".gguf"):
            stem = Path(cleaned).stem.lower()
            if "gemma" in stem:
                return "gemma-4-31b-it"
            return "gemini-4-hydrogen"
        if cleaned.startswith("models/"):
            cleaned = cleaned[len("models/"):]
        return cleaned

    @property
    def is_gemma(self) -> bool:
        return "gemma" in self.model_name.lower()

    def n_ctx(self) -> int:
        return self._n_ctx

    def tokenize(self, text_bytes: bytes, add_bos: bool = False) -> list[int]:
        text = text_bytes.decode("utf-8", errors="ignore") if isinstance(text_bytes, (bytes, bytearray)) else str(text_bytes)
        if not text:
            return [1] if add_bos else []
        pieces = self._TOKEN_SPLIT_RE.findall(text)
        approx = max(len(pieces), int(len(text) / 3.8)) + (1 if add_bos else 0)
        return [1] * max(1, approx)

    def close(self) -> None:
        self._closed = True
        try:
            self.client.close()
        except Exception:
            pass

    @staticmethod
    def _parse_data_uri(data_uri: str) -> tuple[str, bytes]:
        if not data_uri.startswith("data:") or "," not in data_uri:
            raise ValueError(f"Unsupported media URI: {data_uri[:48]}...")
        header, b64_payload = data_uri.split(",", 1)
        mime_type = header[5:].split(";")[0].strip() or "application/octet-stream"
        return mime_type, base64.b64decode(b64_payload)

    @staticmethod
    def _strip_json_fences(text: str) -> str:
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
    def _sanitize_schema(cls, schema: Any) -> Any:
        if not isinstance(schema, dict):
            return schema
        cleaned: dict[str, Any] = {}
        for k, v in schema.items():
            if k == "default":
                continue
            if k == "properties" and isinstance(v, dict):
                props = {pk: cls._sanitize_schema(pv) for pk, pv in v.items()}
                cleaned[k] = props or {"_placeholder": {"type": "string"}}
            elif k == "items" and isinstance(v, dict):
                cleaned[k] = cls._sanitize_schema(v)
            else:
                cleaned[k] = v
        if cleaned.get("type") == "object" and not cleaned.get("properties"):
            cleaned["properties"] = {"_placeholder": {"type": "string"}}
        return cleaned

    @staticmethod
    def _filter_stops(stops: Optional[list[str]]) -> list[str]:
        if not stops:
            return []
        legacy = {"<start_of_turn>", "<end_of_turn>", "<end_of_turn|>", "<|turn|>"}
        return [s for s in stops if s and s not in legacy][:5]

    def _to_genai_contents(
        self,
        messages: list[dict[str, Any]],
        response_format: Optional[dict[str, Any]] = None,
        fold_system: bool = False,
        fold_schema: bool = False,
    ) -> tuple[Optional[str], list[genai_types.Content]]:
        """Convert OpenAI/Project-Void message lists into native `genai_types.Content`."""
        system_chunks: list[str] = []
        raw_turns: list[tuple[str, list[genai_types.Part]]] = []

        for msg in messages:
            role = str(msg.get("role", "user")).strip().lower()
            content = msg.get("content", "")
            if role in ("developer", "system"):
                txt = content.strip() if isinstance(content, str) else json.dumps(content)
                if txt:
                    system_chunks.append(txt)
                continue

            g_role = "model" if role in ("assistant", "model") else "user"
            parts: list[genai_types.Part] = []

            if isinstance(content, str):
                parts.append(genai_types.Part.from_text(text=content))
            elif isinstance(content, list):
                for item in content:
                    if not isinstance(item, dict):
                        parts.append(genai_types.Part.from_text(text=str(item)))
                        continue
                    ptype = item.get("type")
                    if ptype == "text" and item.get("text"):
                        parts.append(genai_types.Part.from_text(text=item["text"]))
                    elif ptype == "image_url":
                        url = item.get("image_url", {}).get("url", "")
                        if url.startswith("data:"):
                            mime, raw = self._parse_data_uri(url)
                            parts.append(genai_types.Part.from_bytes(data=raw, mime_type=mime))
                        elif url:
                            parts.append(genai_types.Part.from_text(text=f"[Media URL: {url}]"))
            else:
                parts.append(genai_types.Part.from_text(text=json.dumps(content, default=str)))

            if not parts:
                parts.append(genai_types.Part.from_text(text=""))

            if raw_turns and raw_turns[-1][0] == g_role:
                raw_turns[-1][1].extend(parts)
            else:
                raw_turns.append((g_role, parts))

        if not raw_turns:
            raw_turns.append(("user", [genai_types.Part.from_text(text="Hello.")]))
        if raw_turns[0][0] != "user":
            raw_turns.insert(0, ("user", [genai_types.Part.from_text(text="Context:")]))

        if fold_schema and response_format and response_format.get("type") == "json_object":
            schema = response_format.get("schema")
            system_chunks.append(
                "Respond ONLY with a valid JSON object matching this schema:\n"
                + json.dumps(schema)
                if schema
                else "Respond ONLY with a valid JSON object."
            )

        system_instruction = "\n\n".join(system_chunks).strip() if system_chunks else None
        if fold_system and system_instruction:
            prefix = genai_types.Part.from_text(
                text=f"[SYSTEM INSTRUCTIONS]\n{system_instruction}\n[END SYSTEM INSTRUCTIONS]\n\n"
            )
            raw_turns[0][1].insert(0, prefix)
            system_instruction = None

        contents = [genai_types.Content(role=r, parts=p) for r, p in raw_turns]
        return system_instruction, contents

    # -------------------------------------------------------------------------
    # NATIVE MODELS API (`client.models.generate_content*`)
    # -------------------------------------------------------------------------
    def generate(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.2,
        top_p: float = 0.9,
        stop: Optional[list[str]] = None,
        stream: bool = False,
        response_format: Optional[dict[str, Any]] = None,
    ):
        """Native `google-genai` Models API call returning text or a text-delta generator."""
        fold = self.is_gemma
        system_instruction, contents = self._to_genai_contents(
            messages=messages,
            response_format=response_format,
            fold_system=fold,
            fold_schema=fold,
        )

        cfg_kwargs: dict[str, Any] = {
            "max_output_tokens": int(max_tokens),
            "temperature": float(temperature),
            "top_p": float(top_p),
        }
        stops = self._filter_stops(stop)
        if stops:
            cfg_kwargs["stop_sequences"] = stops
        if system_instruction and not fold:
            cfg_kwargs["system_instruction"] = system_instruction

        is_json = bool(response_format and response_format.get("type") == "json_object")
        if is_json and not fold:
            cfg_kwargs["response_mime_type"] = "application/json"
            if response_format.get("schema"):
                cfg_kwargs["response_schema"] = self._sanitize_schema(response_format["schema"])

        config = genai_types.GenerateContentConfig(**cfg_kwargs)

        if not stream:
            resp = self.client.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=config,
            )
            text = getattr(resp, "text", None) or ""
            return self._strip_json_fences(text) if is_json else text

        def _gen() -> Generator[str, None, None]:
            for chunk in self.client.models.generate_content_stream(
                model=self.model_name,
                contents=contents,
                config=config,
            ):
                txt = getattr(chunk, "text", None)
                if txt:
                    yield txt

        return _gen()

    def create_chat_completion(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int = 512,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stop: Optional[list[str]] = None,
        stream: bool = False,
        response_format: Optional[dict[str, Any]] = None,
        **_unused,
    ):
        """Legacy llama.cpp/OpenAI-shaped wrapper around native `generate()` for Pyro5 callers."""
        if not stream:
            text = self.generate(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                stop=stop,
                stream=False,
                response_format=response_format,
            )
            return {
                "id": f"genai-{int(time.time() * 1000)}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": self.model_name,
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
                ],
            }

        def _chunk_gen():
            for delta in self.generate(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                stop=stop,
                stream=True,
                response_format=response_format,
            ):
                yield {
                    "id": f"genai-stream-{int(time.time() * 1000)}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": self.model_name,
                    "choices": [{"index": 0, "delta": {"content": delta}, "finish_reason": None}],
                }

        return _chunk_gen()

    # -------------------------------------------------------------------------
    # NATIVE INTERACTIONS API (`client.interactions.create`) + TOOL/MCP LOOP
    # -------------------------------------------------------------------------
    def interact(
        self,
        user_input: Any,
        *,
        registry: Optional[ToolRegistry] = None,
        system_instruction: Optional[str] = None,
        previous_interaction_id: Optional[str] = None,
        max_output_tokens: int = 8192,
        temperature: Optional[float] = None,
        thinking_level: Optional[str] = "high",
        store: bool = True,
        max_tool_rounds: int = 12,
        on_tool_call: Optional[Callable[[str, dict[str, Any]], None]] = None,
    ):
        """
        Run one stateful turn using `client.interactions.create`, automatically
        executing any local Python, shell, or loopback MCP `function_call` steps.
        """
        gen_config: dict[str, Any] = {"max_output_tokens": int(max_output_tokens)}
        if temperature is not None:
            gen_config["temperature"] = float(temperature)
        if thinking_level and not self.is_gemma:
            gen_config["thinking_level"] = thinking_level

        tools = registry.declarations if registry else []
        # Multi-round tool calls require server-side state so `previous_interaction_id` can chain
        effective_store = True if tools else store
        current_input: Any = user_input
        prev_id = previous_interaction_id

        for _ in range(max_tool_rounds):
            kwargs: dict[str, Any] = {
                "model": self.model_name,
                "input": current_input,
                "generation_config": gen_config,
                "store": effective_store,
            }
            if tools:
                kwargs["tools"] = tools
            if prev_id:
                kwargs["previous_interaction_id"] = prev_id
            if system_instruction and not prev_id:
                kwargs["system_instruction"] = system_instruction

            interaction = self.client.interactions.create(**kwargs)
            prev_id = interaction.id

            pending_calls = [
                step for step in (interaction.steps or [])
                if getattr(step, "type", None) == "function_call"
            ]
            if not pending_calls or interaction.status != "requires_action" or registry is None:
                return interaction

            result_steps: list[dict[str, Any]] = []
            for call in pending_calls:
                call_args = call.arguments or {}
                if on_tool_call:
                    on_tool_call(call.name, call_args)
                elif self.verbose:
                    print(f"  [tool -> {call.name}] args={call_args}", file=sys.stderr)
                out_text, is_err = registry.execute(call.name, call_args)
                result_steps.append(
                    {
                        "type": "function_result",
                        "call_id": call.id,
                        "name": call.name,
                        "result": out_text,
                        "is_error": is_err,
                    }
                )
            current_input = result_steps

        raise RuntimeError(f"Exceeded {max_tool_rounds} tool-calling rounds.")

    def stream_interact(
        self,
        user_input: Any,
        *,
        registry: Optional[ToolRegistry] = None,
        system_instruction: Optional[str] = None,
        previous_interaction_id: Optional[str] = None,
        max_output_tokens: int = 8192,
        temperature: Optional[float] = None,
        thinking_level: Optional[str] = "high",
        store: bool = True,
        on_interaction_id: Optional[Callable[[str], None]] = None,
    ) -> Generator[str, None, None]:
        """Stream text deltas directly from `client.interactions.create(stream=True)`."""
        gen_config: dict[str, Any] = {"max_output_tokens": int(max_output_tokens)}
        if temperature is not None:
            gen_config["temperature"] = float(temperature)
        if thinking_level and not self.is_gemma:
            gen_config["thinking_level"] = thinking_level

        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "input": user_input,
            "generation_config": gen_config,
            "store": store,
            "stream": True,
        }
        if registry and registry.declarations:
            kwargs["tools"] = registry.declarations
        if previous_interaction_id:
            kwargs["previous_interaction_id"] = previous_interaction_id
        if system_instruction and not previous_interaction_id:
            kwargs["system_instruction"] = system_instruction

        stream_resp = self.client.interactions.create(**kwargs)
        for event in stream_resp:
            etype = getattr(event, "event_type", None)
            if etype == "step.delta":
                delta = getattr(event, "delta", None)
                if getattr(delta, "type", None) == "text" and getattr(delta, "text", None):
                    yield delta.text
            elif etype in ("interaction.created", "interaction.completed"):
                inter = getattr(event, "interaction", None)
                iid = getattr(inter, "id", None)
                if iid and on_interaction_id:
                    on_interaction_id(iid)


# Backward-compatible class alias
GoogleCloudModelAdapter = GenAICloudAdapter


# =============================================================================
# PYRO5 & LOCAL SERVICE CLASS (`AIStudioGemmaServer`)
# =============================================================================
@Pyro5.api.expose
class AIStudioGemmaServer:
    TARGET_STOPS = ["User:", "<turn>", "</turn>"]

    _ABBREVIATIONS = {
        "mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.", "vs.",
        "etc.", "e.g.", "i.e.", "fig.", "inc.", "ltd.", "co.", "corp.",
        "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.", "sep.",
        "sept.", "oct.", "nov.", "dec.", "py.", "v.",
    }
    _SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

    @staticmethod
    def system_instruction(instructions: Any) -> list[dict[str, str]]:
        text = json.dumps(instructions, indent=2) if isinstance(instructions, dict) else str(instructions)
        return [{"role": "developer", "content": text}]

    @staticmethod
    def user_message(prompt: str) -> dict[str, str]:
        return {"role": "user", "content": prompt}

    @staticmethod
    def basic_message(instructions: str, prompt: str) -> list[dict[str, str]]:
        return [
            {"role": "developer", "content": instructions},
            {"role": "user", "content": prompt},
        ]

    @staticmethod
    def get_text_content(response: Any) -> str:
        if isinstance(response, str):
            return response.strip()
        if hasattr(response, "output_text"):
            return (response.output_text or "").strip()
        return str(response["choices"][0]["message"]["content"]).strip()

    def __init__(
        self,
        verbose: bool = False,
        override_ctx: int = 0,
        model_name: Optional[str] = None,
        api_key: Optional[str] = None,
        thinking_level: Optional[str] = None,
        ai_function_lib: Optional[str] = None,
        enable_google_search: bool = False,
    ):
        global _ACTIVE_SERVER_INSTANCE
        self.is_ready = False
        self.media = MediaServer()
        self.verbose = verbose
        self.inference_lock = threading.RLock()
        self._model_closed = False
        self._chat_sessions = ExitStack()

        chosen_model = model_name or getattr(args, "model", DEFAULT_MODEL)
        chosen_key = api_key if api_key is not None else getattr(args, "key", None)
        chosen_ctx = override_ctx or getattr(args, "override_ctx", 0)
        self.thinking_level = thinking_level or getattr(args, "thinking", "high")
        self.ai_function_lib = ai_function_lib or getattr(args, "ai_function_lib", "/python/ai_function_lib")

        self.model_name = GenAICloudAdapter._normalize_model_id(chosen_model)
        self.device = "google_cloud"
        self.batch_threads = LOGICAL_CORES_INT
        self.chat_handler = None
        self.target_n_ctx = min(int(chosen_ctx), MAX_N_CTX_SIZE) if chosen_ctx > 0 else MAX_N_CTX_SIZE

        self.model = GenAICloudAdapter(
            model_name=self.model_name,
            api_key=chosen_key,
            n_ctx=self.target_n_ctx,
            verbose=self.verbose,
        )
        self.api_key = self.model.api_key
        self.projector_model = self.model

        # Native tool & MCP registry + Interactions session state
        self.tools = ToolRegistry()
        if enable_google_search:
            self.tools.add_builtin("google_search")
        self._last_interaction_id: Optional[str] = None
        self._default_system_instruction: Optional[str] = None

        # Token budget & context bank
        effective_ctx = min(self.target_n_ctx, 91_000) if chosen_ctx == 0 else self.target_n_ctx
        scaled_bank = min(40_000, max(4_096, int(effective_ctx * 0.45)))
        self.budget = TokenBudgetConfig(max_n_ctx=effective_ctx, context_bank_budget=scaled_bank)
        self._token_cache: dict[str, int] = {}
        self._context_bank: dict[str, ContextBankItem] = {}

        if self.verbose:
            print(
                f"[GOOGLE GENAI SERVICE] Model: {self.model_name} | "
                f"Context: {self.target_n_ctx:,} | SDK: google-genai {getattr(genai, '__version__', '')}"
            )

        _ACTIVE_SERVER_INSTANCE = self
        self.is_ready = True

    # -------------------------------------------------------------------------
    # STATEFUL INTERACTIONS, SHELL TOOLS & MCP CONNECTORS
    # -------------------------------------------------------------------------
    def connect_mcp_chat(
        self,
        url: Optional[str] = None,
        participant: str = "ai-studio",
        prefix: str = "chat",
        port: int = DEFAULT_MCP_CHAT_PORT,
        path: str = DEFAULT_MCP_CHAT_PATH,
    ) -> list[str]:
        """Mount a local loopback MCP chat connector (mq-conversation-hub or void-chat)."""
        target_url = url or build_loopback_mcp_url(DEFAULT_MCP_CHAT_HOST, port, path)
        headers = {"X-MX-Participant": participant} if participant else {}
        client = LocalMCPClient(name=prefix, url=target_url, headers=headers)
        try:
            mounted = self.tools.mount_local_mcp(client, prefix=prefix)
        except BaseException:
            client.close()
            raise
        self._chat_sessions.callback(client.close)
        return mounted

    def connect_local_shell(
        self,
        root_dir: Optional[str] = "/python",
        unrestricted: bool = False,
        prefix: str = "shell",
    ) -> list[str]:
        """Mount local bash & file tools directly from `aiStudio_shell_service`."""
        custom_libs_dir = str(Path(__file__).resolve().parent)
        if custom_libs_dir not in sys.path:
            sys.path.insert(0, custom_libs_dir)
        import aiStudio_shell_service
        return aiStudio_shell_service.register_shell_tools(
            self.tools,
            root_dir=None if unrestricted else root_dir,
            prefix=prefix,
        )

    def add_remote_mcp(
        self,
        name: str,
        url: str,
        bearer_token: Optional[str] = None,
    ) -> None:
        """Attach a publicly reachable HTTPS MCP server directly to Interactions API."""
        headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else None
        self.tools.add_remote_mcp(name=name, url=url, headers=headers)

    def load_local_tools(self, lib_dir: Optional[str] = None) -> list[str]:
        """Register `/python/ai_function_lib/*.py` functions as native Gemini tools."""
        return self.tools.load_ai_function_lib(lib_dir or self.ai_function_lib)

    def reset_session(self) -> None:
        self._last_interaction_id = None

    def set_system_instruction(self, text: str) -> None:
        self._default_system_instruction = text

    def chat(
        self,
        prompt: str,
        *,
        system_instruction: Optional[str] = None,
        max_new_tokens: int = 8192,
        temperature: Optional[float] = None,
        thinking_level: Optional[str] = None,
        stateless: bool = False,
        on_tool_call: Optional[Callable[[str, dict[str, Any]], None]] = None,
    ) -> str:
        """
        Stateful multi-turn chat using `client.interactions.create` with automatic
        native tool, shell, and MCP execution.
        """
        sys_inst = system_instruction or self._default_system_instruction
        bank_text, _ = self._get_context_bank_block()
        if bank_text:
            sys_inst = f"{sys_inst}\n\n{bank_text}" if sys_inst else bank_text

        with self.inference_lock:
            interaction = self.model.interact(
                prompt,
                registry=self.tools,
                system_instruction=sys_inst,
                previous_interaction_id=None if stateless else self._last_interaction_id,
                max_output_tokens=max_new_tokens,
                temperature=temperature,
                thinking_level=thinking_level or self.thinking_level,
                store=not stateless,
                on_tool_call=on_tool_call,
            )
            if not stateless:
                self._last_interaction_id = interaction.id
            return (interaction.output_text or "").strip()

    def stream_chat(
        self,
        prompt: str,
        *,
        system_instruction: Optional[str] = None,
        max_new_tokens: int = 8192,
        temperature: Optional[float] = None,
        thinking_level: Optional[str] = None,
        stateless: bool = False,
    ) -> Generator[str, None, None]:
        """Stream text deltas from `client.interactions.create(stream=True)`."""
        sys_inst = system_instruction or self._default_system_instruction
        bank_text, _ = self._get_context_bank_block()
        if bank_text:
            sys_inst = f"{sys_inst}\n\n{bank_text}" if sys_inst else bank_text

        def _capture_id(iid: str) -> None:
            if not stateless:
                self._last_interaction_id = iid

        with self.inference_lock:
            yield from self.model.stream_interact(
                prompt,
                registry=self.tools,
                system_instruction=sys_inst,
                previous_interaction_id=None if stateless else self._last_interaction_id,
                max_output_tokens=max_new_tokens,
                temperature=temperature,
                thinking_level=thinking_level or self.thinking_level,
                store=not stateless,
                on_interaction_id=_capture_id,
            )

    # -------------------------------------------------------------------------
    # TOKEN BUDGET & CONTEXT BANK (Preserved Pyro5 Contract)
    # -------------------------------------------------------------------------
    def configure_token_budget(
        self,
        max_n_ctx: Optional[int] = None,
        context_bank_budget: Optional[int] = None,
        vision_frame_budget: Optional[int] = None,
        max_active_vision_frames: Optional[int] = None,
        vision_ttl_seconds: Optional[float] = None,
        safety_margin: Optional[int] = None,
    ) -> dict[str, Any]:
        if max_n_ctx is not None and max_n_ctx > 0:
            self.budget.max_n_ctx = min(int(max_n_ctx), self.target_n_ctx)
        if context_bank_budget is not None and context_bank_budget >= 0:
            max_safe = max(0, self.get_effective_n_ctx() - self.budget.system_budget - self.budget.safety_margin - 1024)
            self.budget.context_bank_budget = min(int(context_bank_budget), max_safe)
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
        return min(self.model.n_ctx(), self.budget.max_n_ctx)

    def count_text_tokens(self, text: str, add_bos: bool = False) -> int:
        if not text:
            return 0
        key = hashlib.sha256(f"{int(add_bos)}:{text}".encode("utf-8")).hexdigest()
        if key in self._token_cache:
            return self._token_cache[key]
        count = len(self.model.tokenize(text.encode("utf-8"), add_bos=add_bos))
        if len(self._token_cache) > 4096:
            self._token_cache.clear()
        self._token_cache[key] = count
        return count

    @staticmethod
    def _message_has_image(message: dict[str, Any]) -> bool:
        content = message.get("content")
        return isinstance(content, list) and any(
            isinstance(p, dict) and p.get("type") == "image_url" for p in content
        )

    def count_message_tokens(self, message: dict[str, Any]) -> int:
        if "_cached_tokens" in message and not self._message_has_image(message):
            return int(message["_cached_tokens"])
        total = self.budget.jinja_turn_overhead
        content = message.get("content", "")
        if isinstance(content, str):
            total += self.count_text_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    total += self.count_text_tokens(part.get("text", ""))
                elif part.get("type") == "image_url":
                    total += self.budget.estimated_tokens_per_image
        else:
            total += self.count_text_tokens(json.dumps(content, default=str))
        if not self._message_has_image(message):
            message["_cached_tokens"] = total
        return total

    def add_to_context_bank(self, filename: str, content: str) -> dict[str, Any]:
        formatted = f"--- FILE: {filename} ---\n{content}\n--- END FILE: {filename} ---\n"
        file_tokens = self.count_text_tokens(formatted)
        current = sum(item.token_count for k, item in self._context_bank.items() if k != filename)
        if current + file_tokens > self.budget.context_bank_budget:
            rem = max(0, self.budget.context_bank_budget - current)
            return {
                "accepted": False, "filename": filename, "file_tokens": file_tokens,
                "total_bank_tokens": current, "budget": self.budget.context_bank_budget,
                "message": f"Rejected '{filename}' ({file_tokens:,} tokens): exceeds remaining budget ({rem:,}).",
            }
        self._context_bank[filename] = ContextBankItem(filename, formatted, file_tokens)
        new_total = current + file_tokens
        return {
            "accepted": True, "filename": filename, "file_tokens": file_tokens,
            "total_bank_tokens": new_total, "budget": self.budget.context_bank_budget,
            "message": f"Loaded '{filename}' ({file_tokens:,} tokens). Bank: {new_total:,} / {self.budget.context_bank_budget:,}.",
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
        total_tokens = sum(i.token_count for i in self._context_bank.values()) + self.count_text_tokens(header + footer)
        return f"{header}{body}{footer}", total_tokens

    def prune_ephemeral_vision_frames(
        self,
        messages: list[dict[str, Any]],
        now: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        if not messages:
            return []
        now = now or time.time()
        kept_frames = 0
        used_tokens = 0
        last_idx = len(messages) - 1
        out: list[dict[str, Any]] = [{}] * len(messages)

        for idx in range(last_idx, -1, -1):
            msg = messages[idx]
            content = msg.get("content")
            if idx == last_idx or not isinstance(content, list) or not self._message_has_image(msg):
                out[idx] = dict(msg)
                continue
            ts = msg.get("_timestamp")
            expired = self.budget.vision_ttl_seconds > 0 and ts is not None and (now - float(ts)) > self.budget.vision_ttl_seconds
            new_parts: list[dict[str, Any]] = []
            for part in reversed(content):
                if isinstance(part, dict) and part.get("type") == "image_url":
                    if (
                        not expired
                        and kept_frames < self.budget.max_active_vision_frames
                        and (used_tokens + self.budget.estimated_tokens_per_image) <= self.budget.vision_frame_budget
                    ):
                        new_parts.append(part)
                        kept_frames += 1
                        used_tokens += self.budget.estimated_tokens_per_image
                else:
                    new_parts.append(part)
            new_parts.reverse()
            copy_msg = dict(msg)
            if not any(isinstance(p, dict) and p.get("type") == "image_url" for p in new_parts):
                texts = [p.get("text", "") for p in new_parts if isinstance(p, dict) and p.get("type") == "text" and p.get("text")]
                copy_msg["content"] = "\n".join(texts).strip() or "[ephemeral camera frame pruned]"
                copy_msg.pop("_cached_tokens", None)
            else:
                copy_msg["content"] = new_parts
            out[idx] = copy_msg
        return out

    def _normalize_messages_list(self, messages: Any) -> list[dict[str, Any]]:
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except Exception:
                return [{"role": "user", "content": messages}]
        if isinstance(messages, dict):
            if isinstance(messages.get("messages"), list):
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
                    elif isinstance(item.get("messages"), list):
                        flat.extend(dict(s) for s in item["messages"] if isinstance(s, dict) and "role" in s)
                    else:
                        flat.append({"role": "user", "content": json.dumps(item)})
                elif isinstance(item, str):
                    flat.append({"role": "user", "content": item})
        return flat or [{"role": "user", "content": str(messages)}]

    def prepare_budgeted_payload(
        self,
        messages: Any,
        requested_max_new_tokens: int,
        apply_vision_pruning: bool = True,
    ) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
        effective_n_ctx = self.get_effective_n_ctx()
        normalized = self._normalize_messages_list(messages)
        working = self.prune_ephemeral_vision_frames(normalized) if apply_vision_pruning else normalized

        pinned = [dict(m) for m in working if m.get("role") in ("developer", "system")]
        turns = [dict(m) for m in working if m.get("role") not in ("developer", "system")]

        bank_text, bank_tokens = self._get_context_bank_block()
        if bank_text:
            if pinned and isinstance(pinned[0].get("content"), str):
                pinned[0] = {"role": pinned[0]["role"], "content": f"{pinned[0]['content']}\n\n{bank_text}"}
            else:
                pinned.append({"role": "developer", "content": bank_text})

        pinned_tokens = sum(self.count_message_tokens(m) for m in pinned)
        desired_gen = max(32, int(requested_max_new_tokens))
        avail_hist = max(512, effective_n_ctx - desired_gen - self.budget.safety_margin - pinned_tokens)

        kept_rev: list[dict[str, Any]] = []
        used_hist = 0
        idx = len(turns) - 1
        if idx >= 0:
            used_hist += self.count_message_tokens(turns[idx])
            kept_rev.append(turns[idx])
            idx -= 1

        while idx >= 0:
            curr = turns[idx]
            if curr.get("role") in ("assistant", "model") and idx - 1 >= 0 and turns[idx - 1].get("role") == "user":
                pair = self.count_message_tokens(curr) + self.count_message_tokens(turns[idx - 1])
                if used_hist + pair <= avail_hist:
                    kept_rev.extend([curr, turns[idx - 1]])
                    used_hist += pair
                    idx -= 2
                    continue
                break
            tok = self.count_message_tokens(curr)
            if used_hist + tok <= avail_hist:
                kept_rev.append(curr)
                used_hist += tok
                idx -= 1
            else:
                break

        kept = list(reversed(kept_rev))
        while len(kept) > 1 and kept[0].get("role") in ("assistant", "model"):
            used_hist -= self.count_message_tokens(kept.pop(0))

        clean = [{k: v for k, v in m.items() if not k.startswith("_")} for m in pinned + kept]
        total_prompt = pinned_tokens + used_hist + 2
        safe_max = max(16, min(int(requested_max_new_tokens), effective_n_ctx - total_prompt - self.budget.safety_margin))
        telemetry = {
            "n_ctx": effective_n_ctx, "pinned_tokens": pinned_tokens,
            "context_bank_tokens": bank_tokens, "history_tokens": used_hist,
            "total_prompt_tokens": total_prompt, "safe_max_new_tokens": safe_max,
            "messages_kept": len(clean), "messages_dropped": max(0, len(working) - len(clean)),
        }
        return clean, safe_max, telemetry

    def get_token_telemetry(self, messages: Any, requested_max_new_tokens: int = 512) -> dict[str, int]:
        _, _, tel = self.prepare_budgeted_payload(messages, requested_max_new_tokens)
        return tel

    # -------------------------------------------------------------------------
    # CORE INFERENCE & STREAMING ENDPOINTS
    # -------------------------------------------------------------------------
    def inference(self, messages: Any, max_new_tokens: int = 1024, debug: bool = False) -> str:
        resp = self.inference_and_get_response_object(messages, max_new_tokens, debug=debug)
        return self.get_text_content(resp)

    def emote_inference(
        self,
        messages: Any,
        max_new_tokens: int = 512,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = False,
        debug: bool = False,
    ):
        schema = {
            "type": "object",
            "properties": {
                "emotion": {"type": "string", "enum": ["angry", "disgust", "fear", "happy", "neutral", "sad"]},
                "statement": {"type": "string"},
            },
            "required": ["emotion", "statement"],
        }
        t0 = time.time()
        with self.inference_lock:
            budgeted, safe_max, _ = self.prepare_budgeted_payload(messages, max_new_tokens)
            resp = self.model.create_chat_completion(
                messages=budgeted,
                max_tokens=safe_max,
                temperature=temperature,
                top_p=top_p,
                stop=self.TARGET_STOPS,
                stream=stream,
                response_format={"type": "json_object", "schema": schema},
            )
        if debug:
            printTotalRuntime(t0, "emote_inference")
        return resp

    def inference_and_get_response_object(
        self,
        messages: Any,
        max_new_tokens: int = 1024,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = False,
        debug: bool = False,
    ):
        t0 = time.time()
        with self.inference_lock:
            budgeted, safe_max, _ = self.prepare_budgeted_payload(messages, max_new_tokens)
            resp = self.model.create_chat_completion(
                messages=budgeted,
                max_tokens=safe_max,
                temperature=temperature,
                top_p=top_p,
                stop=self.TARGET_STOPS,
                stream=stream,
            )
        if debug and not stream:
            printTotalRuntime(t0, "inference_and_get_response_object")
        return resp

    def stream_inference(
        self,
        messages: Any,
        max_new_tokens: int = 2048,
        temperature: float = 0.085,
        top_p: float = 0.9,
        debug: bool = False,
    ) -> Generator[str, None, None]:
        with self.inference_lock:
            budgeted, safe_max, tel = self.prepare_budgeted_payload(messages, max_new_tokens)
            if debug:
                print(f"[TOKEN MANAGER] Prompt: {tel['total_prompt_tokens']:,}/{tel['n_ctx']:,} | MaxNew: {safe_max:,}")
            yield from self.model.generate(
                budgeted,
                max_tokens=safe_max,
                temperature=temperature,
                top_p=top_p,
                stop=self.TARGET_STOPS,
                stream=True,
            )

    def stream_sentence_inference(
        self,
        messages: Any,
        max_new_tokens: int = 2048,
        temperature: float = 0.085,
        top_p: float = 0.9,
        min_sentence_chars: int = 18,
        debug: bool = False,
    ) -> Generator[str, None, None]:
        buf = ""
        for delta in self.stream_inference(messages, max_new_tokens, temperature, top_p, debug):
            buf += delta
            parts = self._SENTENCE_SPLIT_RE.split(buf)
            if len(parts) <= 1:
                continue
            assembled = ""
            for seg in parts[:-1]:
                cand = f"{assembled} {seg}".strip() if assembled else seg.strip()
                last_word = cand.rsplit(" ", 1)[-1].lower() if cand else ""
                if len(cand) < min_sentence_chars or last_word in self._ABBREVIATIONS:
                    assembled = cand
                else:
                    yield cand
                    assembled = ""
            tail = parts[-1]
            buf = f"{assembled} {tail}".lstrip() if assembled else tail
        if buf.strip():
            yield buf.strip()

    def stream_dual_inference(
        self,
        messages: Any,
        max_new_tokens: int = 2048,
        temperature: float = 0.085,
        top_p: float = 0.9,
        min_sentence_chars: int = 18,
        debug: bool = False,
    ) -> Generator[dict[str, str], None, None]:
        buf = ""
        for delta in self.stream_inference(messages, max_new_tokens, temperature, top_p, debug):
            yield {"type": "token", "text": delta}
            buf += delta
            parts = self._SENTENCE_SPLIT_RE.split(buf)
            if len(parts) <= 1:
                continue
            assembled = ""
            for seg in parts[:-1]:
                cand = f"{assembled} {seg}".strip() if assembled else seg.strip()
                last_word = cand.rsplit(" ", 1)[-1].lower() if cand else ""
                if len(cand) < min_sentence_chars or last_word in self._ABBREVIATIONS:
                    assembled = cand
                else:
                    yield {"type": "sentence", "text": cand}
                    assembled = ""
            tail = parts[-1]
            buf = f"{assembled} {tail}".lstrip() if assembled else tail
        if buf.strip():
            yield {"type": "sentence", "text": buf.strip()}

    # -------------------------------------------------------------------------
    # MULTIMODAL ENDPOINTS (IMAGE, MJPEG VIDEO, AUDIO)
    # -------------------------------------------------------------------------
    def image_inference(self, prompt: str, image_bytes: bytes) -> dict[str, Any]:
        actual = unwrap_pyro_bytes(image_bytes)
        if actual.startswith(b"\xff\xd8\xff"):
            fmt = "jpeg"
        elif actual.startswith(b"\x89PNG\r\n\x1a\n"):
            fmt = "png"
        elif actual.startswith(b"RIFF") and actual[8:12] == b"WEBP":
            fmt = "webp"
        else:
            with Image.open(BytesIO(actual)) as img:
                fmt = (img.format or "jpeg").lower()
        uri = f"data:image/{fmt};base64,{base64.b64encode(actual).decode('ascii')}"
        with self.inference_lock:
            return self.model.create_chat_completion(
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": f"Context: The user provided this image.\nInstruction: {prompt}"},
                        {"type": "image_url", "image_url": {"url": uri}},
                    ],
                }],
                max_tokens=512,
                temperature=0.25,
            )

    @staticmethod
    def _sample_mjpeg_frames(motion_jpeg: bytes, max_frames: int) -> list[bytes]:
        splits = motion_jpeg.split(b"\xff\xd8")
        frames = [b"\xff\xd8" + part for part in splits[1:] if part]
        if not frames:
            raise ValueError("No JPEG SOI markers (0xFFD8) found in motion_jpeg payload.")
        if len(frames) <= max_frames:
            return frames
        step = len(frames) / max_frames
        return [frames[int(i * step)] for i in range(max_frames)]

    def video_inference_payload(
        self, payload: Any, motion_jpeg: Optional[bytes] = None, max_frames: int = 8
    ) -> dict[str, Any]:
        raw = unwrap_pyro_bytes(motion_jpeg)
        if not raw:
            raise ValueError("motion_jpeg payload is empty.")
        if isinstance(payload, str):
            payload = json.loads(payload)
        sampled = self._sample_mjpeg_frames(raw, max_frames)
        content: list[dict[str, Any]] = [
            {"type": "text", "text": "Context: Video stream feed from within the operating framework."}
        ]
        for fb in sampled:
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(fb).decode('ascii')}"}})
        msgs = list(payload) + [{"role": "user", "content": content, "_timestamp": time.time()}]
        with self.inference_lock:
            budgeted, safe_max, _ = self.prepare_budgeted_payload(msgs, getattr(self, "max_output_tokens", 150), True)
            return self.model.create_chat_completion(messages=budgeted, max_tokens=safe_max, temperature=0.2)

    def video_inference(
        self, prompt: Any, motion_jpeg: Optional[bytes] = None, max_frames: int = 8
    ) -> dict[str, Any]:
        if isinstance(prompt, (bytes, bytearray, dict)) and (motion_jpeg is None or isinstance(motion_jpeg, str)):
            prompt, motion_jpeg = str(motion_jpeg or ""), prompt
        raw = unwrap_pyro_bytes(motion_jpeg)
        if not raw:
            raise ValueError("motion_jpeg payload is empty.")
        sampled = self._sample_mjpeg_frames(raw, max_frames)
        content: list[dict[str, Any]] = [
            {"type": "text", "text": f"Context: Video stream feed.\nInstruction: {prompt}"}
        ]
        for fb in sampled:
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(fb).decode('ascii')}"}})
        with self.inference_lock:
            return self.model.create_chat_completion(
                messages=[{"role": "user", "content": content}],
                max_tokens=getattr(self, "max_output_tokens", 128),
                temperature=0.2,
            )

    video_inference_v2 = video_inference

    def audio_inference(
        self,
        prompt: str,
        source_numpy_ndarray_to_bytes: Any,
        sample_rate: int,
        source_numpy_ndarray_dtype: str,
        source_numpy_ndarray_shape: tuple,
        temperature: float = 0.085,
        max_new_tokens: int = 512,
    ) -> dict[str, Any]:
        raw = unwrap_pyro_bytes(source_numpy_ndarray_to_bytes)
        arr = numpy.frombuffer(raw, dtype=source_numpy_ndarray_dtype).reshape(source_numpy_ndarray_shape)
        wav = pcm16_wav_bytes_in_memory(arr, int(sample_rate))
        uri = f"data:audio/wav;base64,{base64.b64encode(wav).decode('ascii')}"
        with self.inference_lock:
            return self.model.create_chat_completion(
                messages=[{"role": "user", "content": [{"type": "image_url", "image_url": {"url": uri}}, {"type": "text", "text": prompt}]}],
                max_tokens=max_new_tokens,
                temperature=temperature,
            )

    def audio_input_inference(
        self,
        messages: list[dict[str, Any]],
        source_numpy_ndarray_to_bytes: Any,
        sample_rate: int,
        source_numpy_ndarray_dtype: str,
        source_numpy_ndarray_shape: tuple,
        return_full_response: bool = False,
        max_new_tokens: int = 512,
    ) -> Any:
        raw = unwrap_pyro_bytes(source_numpy_ndarray_to_bytes)
        arr = numpy.frombuffer(raw, dtype=source_numpy_ndarray_dtype).reshape(source_numpy_ndarray_shape)
        wav = pcm16_wav_bytes_in_memory(arr, int(sample_rate))
        uri = f"data:audio/wav;base64,{base64.b64encode(wav).decode('ascii')}"
        local_msgs = list(messages) + [{
            "role": "user",
            "content": [{"type": "image_url", "image_url": {"url": uri}}, {"type": "text", "text": "Respond to the user's spoken audio input."}],
            "_timestamp": time.time(),
        }]
        with self.inference_lock:
            budgeted, safe_max, _ = self.prepare_budgeted_payload(local_msgs, max_new_tokens, True)
            resp = self.model.create_chat_completion(messages=budgeted, max_tokens=safe_max, temperature=0.1)
        return resp if return_full_response else self.get_text_content(resp)

    # -------------------------------------------------------------------------
    # NATIVE GENAI TOOL CALLING (`function_inference` & `multi_inference`)
    # -------------------------------------------------------------------------
    def function_inference(
        self,
        messages: Any,
        max_new_tokens: int = 2048,
        temperature: float = 0.1,
        lib_dir: Optional[str] = None,
        reload_tools: bool = False,
        debug: bool = False,
    ) -> dict[str, Any]:
        """Native Interactions API tool calling over `/python/ai_function_lib` + mounted MCP/shell tools."""
        if reload_tools or not self.tools._handlers:
            self.load_local_tools(lib_dir or self.ai_function_lib)

        normalized = self._normalize_messages_list(messages)
        sys_parts = [str(m["content"]) for m in normalized if m.get("role") in ("developer", "system")]
        user_parts = [str(m["content"]) for m in normalized if m.get("role") not in ("developer", "system")]
        prompt = "\n\n".join(user_parts) or "Hello."
        sys_inst = "\n\n".join(sys_parts) or self._default_system_instruction

        called_log: list[dict[str, Any]] = []

        def _record(name: str, call_args: dict[str, Any]) -> None:
            called_log.append({"name": name, "arguments": call_args})
            if debug or self.verbose:
                print(f"[TOOL CALL] {name}({call_args})", file=sys.stderr)

        with self.inference_lock:
            interaction = self.model.interact(
                prompt,
                registry=self.tools,
                system_instruction=sys_inst,
                max_output_tokens=max_new_tokens,
                temperature=temperature,
                thinking_level=self.thinking_level,
                store=True,
                on_tool_call=_record,
            )

        return {
            "called": bool(called_log),
            "status": "success" if interaction.status == "completed" else str(interaction.status),
            "tools_called": called_log,
            "interaction_id": interaction.id,
            "response": (interaction.output_text or "").strip(),
        }

    def multi_inference(
        self,
        messages: Any,
        max_new_tokens: int = 2048,
        temperature: float = 0.1,
        lib_dir: Optional[str] = None,
        reload_tools: bool = False,
        debug: bool = False,
    ) -> dict[str, Any]:
        res = self.function_inference(
            messages=messages,
            max_new_tokens=max_new_tokens,
            temperature=temperature,
            lib_dir=lib_dir,
            reload_tools=reload_tools,
            debug=debug,
        )
        return {"role": "assistant", "content": res["response"]}

    def close(self) -> None:
        if not self._model_closed:
            self._model_closed = True
            try:
                self._chat_sessions.close()
            finally:
                self.model.close()


# =============================================================================
# CLI ENTRYPOINT
# =============================================================================
def main() -> None:
    cli = build_arg_parser().parse_args()
    server = AIStudioGemmaServer(
        verbose=cli.verbose,
        override_ctx=cli.override_ctx,
        model_name=cli.model,
        api_key=cli.key,
        thinking_level=cli.thinking,
        ai_function_lib=cli.ai_function_lib,
        enable_google_search=cli.google_search,
    )

    if cli.instruction_path and Path(cli.instruction_path).is_file():
        sys_text = (
            Path(cli.instruction_path)
            .read_text(encoding="utf-8")
            .strip()
            .replace("@_max_new_tokens", str(cli.max_new_tokens))
        )
        server.set_system_instruction(sys_text)
    else:
        gemini_md = Path.home() / ".gemini/GEMINI.md"
        if gemini_md.is_file():
            server.set_system_instruction(gemini_md.read_text(encoding="utf-8"))

    if cli.load_tools:
        loaded = server.load_local_tools(cli.ai_function_lib)
        if cli.verbose:
            print(f"[TOOLS] Loaded {len(loaded)} local functions: {loaded}", file=sys.stderr)

    if cli.shell_tools:
        mounted_shell = server.connect_local_shell(root_dir=cli.shell_root)
        if cli.verbose:
            print(f"[SHELL] Mounted {len(mounted_shell)} tools: {mounted_shell}", file=sys.stderr)

    chat_url = cli.mcp_chat_url
    if not chat_url and cli.mcp_chat_port > 0:
        chat_url = build_loopback_mcp_url(DEFAULT_MCP_CHAT_HOST, cli.mcp_chat_port, cli.mcp_chat_path)
    if chat_url:
        try:
            mounted = server.connect_mcp_chat(url=chat_url, participant=cli.mcp_participant)
            if cli.verbose:
                print(f"[MCP] Mounted {len(mounted)} tools from {chat_url}: {mounted}", file=sys.stderr)
        except Exception as exc:
            print(f"[MCP WARNING] Failed connecting to {chat_url}: {exc}", file=sys.stderr)

    if cli.remote_mcp_url:
        server.add_remote_mcp(
            name="void-workspace",
            url=cli.remote_mcp_url,
            bearer_token=os.environ.get("VOID_API_TOKEN"),
        )

    try:
        if cli.interactive or not cli.question:
            print(f"Connected to {server.model_name} (thinking={server.thinking_level}). Type 'exit' to quit.\n")
            while True:
                try:
                    prompt = input("you> ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if not prompt or prompt.lower() in {"exit", "quit"}:
                    break
                t0 = time.time()
                reply = server.chat(prompt, max_new_tokens=cli.max_new_tokens)
                print(f"\n{cli.mcp_participant}> {reply}")
                if cli.verbose:
                    print(f"[{getTotalRuntime(t0)}]")
                print()
        else:
            t0 = time.time()
            reply = server.chat(cli.question, max_new_tokens=cli.max_new_tokens, stateless=True)
            print(reply)
            if cli.verbose:
                print(f"\n[{getTotalRuntime(t0)}]", file=sys.stderr)
    finally:
        server.close()


if __name__ == "__main__":
    main()
