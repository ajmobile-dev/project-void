"""
ClaudeServer: a Pyro5 server that does for the Claude API what gemma4_server.py
does for llama-server. Clients switch by Pyro5 URI only: the kept methods have
the same names, parameters and return shapes as Gemma4Server.

Design: docs/architecture/2026-11-26-claude-server.md (Jules).
Phase 1 owners: Sam (C1-C4: config, translation, text and streaming calls,
launcher) and Steve (C5-C7: vision, emote, token and context methods).

Rules this file follows:
- Official `anthropic` SDK only (1.x). One client, shared by all Pyro5 threads.
- The API key is never read from config, logged or passed explicitly:
  anthropic.Anthropic() resolves ANTHROPIC_API_KEY (or an `ant auth login`
  profile) itself.
- Does not import gemma4_server (its module-level argparse would run).
- temperature / top_p are accepted for signature compatibility and ignored:
  current Claude models reject them.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Generator, Iterator, Optional

import Pyro5.api

try:
    import anthropic
except ImportError:  # tests can inject a fake client without the SDK installed
    anthropic = None

import claude_messages as cm
from claude_messages import unwrap_pyro_bytes  # noqa: F401  (re-exported for Steve's image code)

log = logging.getLogger("claude_server")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
STREAM_THRESHOLD_TOKENS = 16_000  # above this, non-streaming calls go through the streaming API
SLOTS = ("chat", "vision", "emote", "router")


def credential_source(env: Optional[dict] = None) -> Optional[str]:
    """Where the SDK will find a credential, or None. Never returns the credential itself."""
    env = os.environ if env is None else env
    if env.get("ANTHROPIC_API_KEY"):
        return "ANTHROPIC_API_KEY"
    if env.get("ANTHROPIC_AUTH_TOKEN"):
        return "ANTHROPIC_AUTH_TOKEN"
    if env.get("ANTHROPIC_PROFILE"):
        return f"ant profile {env['ANTHROPIC_PROFILE']!r}"
    profile_dir = Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "anthropic"
    if profile_dir.is_dir() and any(profile_dir.iterdir()):
        return f"ant auth profile in {profile_dir}"
    return None


# =============================================================================
# Config
# =============================================================================


class ClaudeConfig:
    """Loaded from configs/init.claude-*.json. Holds no credentials."""

    @staticmethod
    def build(json_config_path: str) -> "ClaudeConfig":
        with open(json_config_path, "r") as f:
            return ClaudeConfig(**json.load(f))

    def __init__(
        self,
        instruction_path: Optional[str] = None,
        server_name: str = "claude",
        port: int = 3082,
        model: str = "claude-opus-5-5",
        model_map: Optional[dict] = None,
        effort_map: Optional[dict] = None,
        thinking_headroom_tokens: int = 2048,
        max_input_tokens: int = 200_000,
        max_tool_rounds: int = 4,
        fallbacks: Any = "default",
        request_timeout: float = 120,
        max_retries: int = 2,
        api_key_env: str = "ANTHROPIC_API_KEY",
        **extra,
    ):
        for secret_key in ("api_key", "anthropic_api_key", "key"):
            if secret_key in extra:
                raise ValueError(f"config must not contain {secret_key!r}: the key comes from the environment")
        self.instruction_path = instruction_path
        self.server_name = server_name
        self.port = int(port)
        self.model = model
        self.model_map = dict(model_map or {})
        self.effort_map = {"chat": "low", "vision": "low", "emote": "low", "router": "medium"}
        self.effort_map.update(effort_map or {})
        self.thinking_headroom_tokens = int(thinking_headroom_tokens)
        self.max_input_tokens = int(max_input_tokens)
        self.max_tool_rounds = int(max_tool_rounds)
        self.fallbacks = fallbacks
        self.request_timeout = float(request_timeout)
        self.max_retries = int(max_retries)
        self.api_key_env = api_key_env
        self.extra = extra

    def model_for(self, slot: str) -> str:
        return self.model_map.get(slot) or self.model

    def effort_for(self, slot: str) -> Optional[str]:
        return self.effort_map.get(slot)

    def make_server(self, verbose: bool = False, client: Any = None) -> "ClaudeServer":
        return ClaudeServer(config=self, verbose=verbose, client=client)


# =============================================================================
# Errors
# =============================================================================


def map_error(e: Exception) -> RuntimeError:
    """SDK exception -> RuntimeError with a bracketed code that survives Pyro5 (design §8)."""
    if anthropic is None or not isinstance(e, getattr(anthropic, "APIError", ())):
        return RuntimeError(f"[Upstream] {type(e).__name__}: {e}")
    msg = getattr(e, "message", None) or str(e)
    if isinstance(e, anthropic.BadRequestError):
        return RuntimeError(f"[BadRequest] {msg}")
    if isinstance(e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return RuntimeError(f"[AuthFailed] {msg}")
    if isinstance(e, anthropic.NotFoundError):
        return RuntimeError(f"[ModelNotFound] {msg}")
    if isinstance(e, anthropic.RateLimitError):
        retry_after = ""
        resp = getattr(e, "response", None)
        if resp is not None:
            retry_after = resp.headers.get("retry-after", "")
        return RuntimeError(f"[RateLimited] retry-after={retry_after or '?'} {msg}")
    if isinstance(e, anthropic.APIStatusError):
        status = getattr(e, "status_code", 0) or 0
        code = "[Upstream]" if status >= 500 else "[BadRequest]"
        return RuntimeError(f"{code} HTTP {status}: {msg}")
    if isinstance(e, anthropic.APIConnectionError):  # includes APITimeoutError
        return RuntimeError(f"[Network] {type(e).__name__}: {msg}")
    return RuntimeError(f"[Upstream] {type(e).__name__}: {msg}")


class _StreamResult:
    """Filled in by ClaudeServer._stream once the stream ends."""

    def __init__(self):
        self.message: Any = None


# =============================================================================
# Server
# =============================================================================


@Pyro5.api.expose
class ClaudeServer:
    # --- static helpers: same as Gemma4Server ---------------------------------

    @staticmethod
    def system_instruction(instructions) -> list[dict]:
        instructions = json.dumps(instructions, indent=2) if isinstance(instructions, dict) else instructions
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

    # --- lifecycle -------------------------------------------------------------

    def __init__(self, config: Optional[ClaudeConfig] = None, verbose: bool = False, client: Any = None):
        self.config = config or ClaudeConfig()
        self.verbose = bool(verbose)
        if client is None:
            if anthropic is None:
                raise RuntimeError("[Setup] the anthropic package is not installed: pip install 'anthropic>=1,<2'")
            client = anthropic.Anthropic(timeout=self.config.request_timeout, max_retries=self.config.max_retries)
        self.client = client
        self._lock = threading.Lock()
        self.last_usage: dict[str, Any] = {}
        self.is_ready = True

    def close(self):
        close = getattr(self.client, "close", None)
        if callable(close):
            close()

    # --- extension points for Steve's C5 / C7 ----------------------------------

    def _prepare(self, messages: Any, max_new_tokens: int) -> tuple[list[dict], int]:
        """Budgeting hook. C7 replaces the body with prepare_budgeted_payload()."""
        return cm.normalize(messages), int(max_new_tokens)

    def _context_bank_text(self) -> str:
        """Context Bank as one text block. C7 fills it in."""
        return ""

    # --- request building --------------------------------------------------------

    def _request(self, slot: str, messages: Any, max_new_tokens: int, **extra) -> dict:
        """Builds the keyword arguments for client.beta.messages.create / stream."""
        prepared, max_new = self._prepare(messages, max_new_tokens)
        system, claude_messages = cm.to_claude(prepared, self._context_bank_text())
        cfg = self.config
        kw: dict[str, Any] = {
            "model": cfg.model_for(slot),
            # thinking tokens count against max_tokens, so add headroom (design §4.4)
            "max_tokens": max(1, int(max_new)) + cfg.thinking_headroom_tokens,
            "messages": claude_messages,
        }
        if system:
            kw["system"] = system
        output_config: dict[str, Any] = {}
        effort = cfg.effort_for(slot)
        if effort:
            output_config["effort"] = effort
        output_config.update(extra.pop("output_config", None) or {})
        if output_config:
            kw["output_config"] = output_config
        if cfg.fallbacks:
            kw["betas"] = [FALLBACK_BETA]
            kw["fallbacks"] = cfg.fallbacks
        kw.update(extra)
        return kw

    def _log_reply(self, slot: str, kw: dict, message: Any, started: float, debug: bool):
        usage = cm.usage_dict(cm._get(message, "usage"))
        info = {
            "slot": slot,
            "model": cm._get(message, "model") or kw.get("model"),
            "effort": (kw.get("output_config") or {}).get("effort"),
            "stop_reason": cm._get(message, "stop_reason"),
            "request_id": cm._get(message, "_request_id") or "",
            "latency_s": round(time.time() - started, 3),
            **usage,
        }
        with self._lock:
            self.last_usage = info
        if cm._get(message, "stop_reason") == "refusal":
            details = cm._plain(cm._get(message, "stop_details"))
            log.warning("refusal on slot %s (request %s): %s", slot, info["request_id"], details)
        if debug or self.verbose:
            print(f"[CLAUDE] {json.dumps(info)}", flush=True)

    # --- the two primitives ------------------------------------------------------

    def _call(self, slot: str, messages: Any, max_new_tokens: int, debug: bool = False, **extra) -> Any:
        """One complete reply (a Claude Message). Large outputs go through the streaming API."""
        kw = self._request(slot, messages, max_new_tokens, **extra)
        started = time.time()
        try:
            if kw["max_tokens"] > STREAM_THRESHOLD_TOKENS:
                with self.client.beta.messages.stream(**kw) as stream:
                    message = stream.get_final_message()
            else:
                message = self.client.beta.messages.create(**kw)
        except Exception as e:
            raise map_error(e) from e
        self._log_reply(slot, kw, message, started, debug)
        return message

    def _stream(
        self, slot: str, messages: Any, max_new_tokens: int, debug: bool = False,
        result: Optional[_StreamResult] = None, **extra,
    ) -> Generator[str, None, None]:
        """Yields text deltas only (thinking is never yielded). Stopping early closes the HTTP stream."""
        kw = self._request(slot, messages, max_new_tokens, **extra)
        started = time.time()
        try:
            with self.client.beta.messages.stream(**kw) as stream:
                for text in stream.text_stream:
                    if text:
                        yield text
                message = stream.get_final_message()
        except GeneratorExit:
            raise
        except Exception as e:
            raise map_error(e) from e
        if result is not None:
            result.message = message
        self._log_reply(slot, kw, message, started, debug)

    # =========================================================================
    # TEXT ENDPOINTS (same signatures as Gemma4Server)
    # =========================================================================

    def inference(self, messages, max_new_tokens: int, debug: bool = False) -> str:
        resp = self.inference_and_get_response_object(messages, max_new_tokens, debug=debug)
        return self.get_text_content(resp)

    def inference_and_get_response_object(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,  # ignored: rejected by current Claude models
        top_p: float = 0.9,          # ignored
        stream: bool = False,
        debug: bool = False,
    ):
        if not stream:
            return cm.to_chat_completion(self._call("chat", messages, max_new_tokens, debug=debug))
        return self._chunk_stream("chat", messages, max_new_tokens, debug)

    def _chunk_stream(self, slot: str, messages, max_new_tokens: int, debug: bool, **extra) -> Iterator[dict]:
        """OpenAI-style chunk dicts, ending with one chunk that carries finish_reason."""
        result = _StreamResult()
        model = self.config.model_for(slot)
        for text in self._stream(slot, messages, max_new_tokens, debug=debug, result=result, **extra):
            yield cm.chunk(text, model=model)
        final = result.message
        yield cm.chunk(
            None,
            model=cm._get(final, "model") or model,
            msg_id=cm._get(final, "id") or "",
            finish=cm.finish_reason(cm._get(final, "stop_reason")) or "stop",
        )

    def stream_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,  # ignored
        top_p: float = 0.9,          # ignored
        stream: bool = True,
        debug: bool = False,
    ) -> Generator[str, None, None]:
        """Streaming generator of text deltas."""
        yield from self._stream("chat", messages, max_new_tokens, debug=debug)

    def stream_sentence_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,  # ignored
        top_p: float = 0.9,          # ignored
        min_sentence_chars: int = 18,
        debug: bool = False,
    ) -> Generator[str, None, None]:
        """Yields complete sentences as soon as boundary punctuation is detected (for TTS)."""
        token_gen = self.stream_inference(messages, max_new_tokens, stream=True, debug=debug)
        for kind, text in cm.sentence_chunks(token_gen, min_sentence_chars):
            if kind == "sentence":
                yield text

    def stream_dual_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,  # ignored
        top_p: float = 0.9,          # ignored
        min_sentence_chars: int = 18,
        debug: bool = False,
    ) -> Generator[dict[str, str], None, None]:
        """Yields {"type": "token", "text"} for every delta and {"type": "sentence", "text"} at boundaries."""
        token_gen = self.stream_inference(messages, max_new_tokens, stream=True, debug=debug)
        for kind, text in cm.sentence_chunks(token_gen, min_sentence_chars):
            yield {"type": kind, "text": text}

    def get_last_usage(self) -> dict:
        """Usage, cache hits, latency and request id of the last completed call."""
        with self._lock:
            return dict(self.last_usage)


# =============================================================================
# Smoke test: python3 custom_libs/claude_server.py -c configs/init.claude-opus-5-5.json
# =============================================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="ClaudeServer smoke test (one question, then exit)")
    parser.add_argument("-c", "--config_json_filepath", required=True)
    parser.add_argument("-q", "--question", default="State your full designation, the time and date please.")
    parser.add_argument("-d", "--verbose", action="store_true")
    a = parser.parse_args()
    if not credential_source():
        sys.exit("No Anthropic credential found: set ANTHROPIC_API_KEY (or run `ant auth login`).")
    cfg = ClaudeConfig.build(a.config_json_filepath)
    server = cfg.make_server(verbose=a.verbose)
    instructions = Path(cfg.instruction_path).read_text().strip() if cfg.instruction_path else "You are a helpful assistant."
    for sentence in server.stream_sentence_inference(ClaudeServer.basic_message(instructions, a.question), 200):
        print(sentence, flush=True)
    print(json.dumps(server.get_last_usage(), indent=2))
    server.close()
