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

import hashlib
import json
import logging
import os
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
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
# Budgeting state (Steve, C7). Same fields as gemma4_server.py, Claude-sized.
# =============================================================================


@dataclass
class TokenBudgetConfig:
    """Token budgets. max_n_ctx is a cost cap on the prompt (config max_input_tokens), not the model limit."""
    max_n_ctx: int = 200_000
    context_bank_budget: int = 40_000       # 'M' key: uploaded files
    vision_frame_budget: int = 6_400        # 'V' key: historical camera frames
    max_active_vision_frames: int = 3       # keep only the newest frames in past turns
    vision_ttl_seconds: float = 45.0        # strip historical frames older than this (0 = off)
    estimated_tokens_per_image: int = 1_600  # Claude bills about (width x height) / 750, capped near 1,600
    message_overhead: int = 4               # per-message framing
    safety_margin: int = 512


@dataclass
class ContextBankItem:
    """A file or code snippet uploaded into the Context Bank ('M' key)."""
    filename: str
    content: str
    token_count: int
    added_at: float = field(default_factory=time.time)


TOKEN_CACHE_SIZE = 4096
EXACT_COUNT_FRACTION = 0.5  # budgeting uses estimates until the prompt looks this full, then counts exactly

# Emotion reply for emote_inference (Steve, C6). Same as Gemma's, plus additionalProperties: false
# (required by structured output).
EMOTION_SCHEMA = {
    "type": "object",
    "properties": {
        "emotion": {"type": "string", "enum": ["angry", "disgust", "fear", "happy", "neutral", "sad"]},
        "statement": {"type": "string"},
    },
    "required": ["emotion", "statement"],
    "additionalProperties": False,
}


def _unsupported(method: str, what: str) -> RuntimeError:
    return RuntimeError(f"[ModalityUnsupported] {method}: Claude takes no {what} input; use the Gemma server")


def estimate_text_tokens(text: str) -> int:
    """Cheap local estimate (about 3.5 characters per token), used before an exact count is needed."""
    return max(1, (len(text) * 2 + 6) // 7) if text else 0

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
        self._init_budget_state()
        self.is_ready = True

    def close(self):
        close = getattr(self.client, "close", None)
        if callable(close):
            close()

    # --- extension points for Steve's C5 / C7 ----------------------------------

    def _prepare(self, messages: Any, max_new_tokens: int) -> tuple[list[dict], int]:
        """Budgeting hook: trims the prompt to max_input_tokens (C7)."""
        prepared, max_new, _ = self.prepare_budgeted_payload(messages, max_new_tokens)
        return prepared, max_new

    def _context_bank_text(self) -> str:
        """Context Bank as one text block; to_claude puts it in the second cached system block (C7)."""
        return self._get_context_bank_block()[0]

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

    # =========================================================================
    # VISION (Steve, C5)
    # =========================================================================

    def image_inference(self, prompt: str, image_bytes: bytes):
        """One image plus an instruction. Returns a chat-completion dict, like Gemma4Server."""
        try:
            block = cm.image_block(image_bytes)  # unwraps serpent bytes, media type from magic bytes
        except ValueError as e:
            raise RuntimeError(str(e)) from e
        # "<image>" is a Gemma template token; Claude gets the image as a block instead.
        prompt = str(prompt or "").replace("<image>", "").strip()
        messages = [{
            "role": "user",
            "content": [
                block,  # image first, then the text: Claude's recommended order
                {"type": "text", "text": f"Context: The user provided this image file.\nInstruction: {prompt}"},
            ],
        }]
        return cm.to_chat_completion(self._call("vision", messages, 512))

    def video_inference_payload(self, payload: list, motion_jpeg: bytes = None, max_frames: int = 8) -> dict:
        raise _unsupported("video_inference_payload", "video")

    def video_inference(self, prompt: str, motion_jpeg: bytes = None, max_frames: int = 8) -> dict:
        raise _unsupported("video_inference", "video")

    @staticmethod
    def _is_image_part(part: Any) -> bool:
        return isinstance(part, dict) and part.get("type") in ("image_url", "image")

    @classmethod
    def _message_has_image(cls, message: dict[str, Any]) -> bool:
        content = message.get("content")
        return isinstance(content, list) and any(cls._is_image_part(p) for p in content)

    def prune_ephemeral_vision_frames(
        self,
        messages: list[dict[str, Any]],
        now: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        """
        Same rule as Gemma4Server. Walks messages newest -> oldest:
        - always keeps the images in the last message;
        - across older messages keeps at most max_active_vision_frames images, newer than
          vision_ttl_seconds and within vision_frame_budget; strips the rest and keeps the text.
        Every image sent to Claude is billed, so this matters more here than on Gemma.
        """
        if not messages:
            return []

        budget = self.budget
        now = now or time.time()
        kept_frames = 0
        used_vision_tokens = 0
        last_idx = len(messages) - 1
        pruned: list[dict[str, Any]] = [None] * len(messages)  # type: ignore

        for idx in range(last_idx, -1, -1):
            msg = messages[idx]
            content = msg.get("content")
            if idx == last_idx or not isinstance(content, list) or not self._message_has_image(msg):
                pruned[idx] = dict(msg)
                continue

            msg_ts = msg.get("_timestamp")
            is_expired = (
                budget.vision_ttl_seconds > 0
                and msg_ts is not None
                and (now - float(msg_ts)) > budget.vision_ttl_seconds
            )

            new_parts: list[Any] = []
            for part in reversed(content):
                if self._is_image_part(part):
                    can_keep = (
                        not is_expired
                        and kept_frames < budget.max_active_vision_frames
                        and used_vision_tokens + budget.estimated_tokens_per_image <= budget.vision_frame_budget
                    )
                    if can_keep:
                        new_parts.append(part)
                        kept_frames += 1
                        used_vision_tokens += budget.estimated_tokens_per_image
                else:
                    new_parts.append(part)
            new_parts.reverse()

            msg_copy = dict(msg)
            if not any(self._is_image_part(p) for p in new_parts):
                texts = [
                    p.get("text", "") for p in new_parts
                    if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
                ]
                msg_copy["content"] = "\n".join(texts).strip() or "[ephemeral camera frame pruned]"
                msg_copy.pop("_cached_tokens", None)
            else:
                msg_copy["content"] = new_parts
            pruned[idx] = msg_copy

        return pruned

    # =========================================================================
    # EMOTE (Steve, C6)
    # =========================================================================

    def emote_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,  # ignored: rejected by current Claude models
        top_p: float = 0.9,          # ignored
        stream: bool = False,
        debug: bool = False,
    ):
        """Reply as {"emotion", "statement"} JSON via structured output.

        stream=False returns a chat-completion dict whose content is the JSON string.
        stream=True yields chunk dicts of the JSON text; it only parses once complete.
        """
        extra = {"output_config": {"format": {"type": "json_schema", "schema": EMOTION_SCHEMA}}}
        if stream:
            return self._chunk_stream("emote", messages, max_new_tokens, debug, **extra)
        return cm.to_chat_completion(self._call("emote", messages, max_new_tokens, debug=debug, **extra))

    # =========================================================================
    # TOKENS, BUDGET AND CONTEXT BANK (Steve, C7)
    # =========================================================================

    def _init_budget_state(self):
        self.budget = TokenBudgetConfig(max_n_ctx=self.config.max_input_tokens)
        self._budget_lock = threading.RLock()  # token cache, budget and context bank
        self._token_cache: OrderedDict[str, int] = OrderedDict()
        self._context_bank: dict[str, ContextBankItem] = {}

    def configure_token_budget(
        self,
        max_n_ctx: Optional[int] = None,
        context_bank_budget: Optional[int] = None,
        vision_frame_budget: Optional[int] = None,
        max_active_vision_frames: Optional[int] = None,
        vision_ttl_seconds: Optional[float] = None,
        safety_margin: Optional[int] = None,
    ) -> dict[str, Any]:
        """Tune budgets at runtime. max_n_ctx can't exceed the config's max_input_tokens."""
        b = self.budget
        with self._budget_lock:
            if max_n_ctx is not None and max_n_ctx > 0:
                b.max_n_ctx = min(int(max_n_ctx), self.config.max_input_tokens)
            if context_bank_budget is not None and context_bank_budget >= 0:
                max_safe_bank = max(0, self.get_effective_n_ctx() - b.safety_margin - 1024)
                b.context_bank_budget = min(int(context_bank_budget), max_safe_bank)
            if vision_frame_budget is not None and vision_frame_budget >= 0:
                b.vision_frame_budget = int(vision_frame_budget)
            if max_active_vision_frames is not None and max_active_vision_frames >= 0:
                b.max_active_vision_frames = int(max_active_vision_frames)
            if vision_ttl_seconds is not None and vision_ttl_seconds >= 0:
                b.vision_ttl_seconds = float(vision_ttl_seconds)
            if safety_margin is not None and safety_margin >= 64:
                b.safety_margin = int(safety_margin)
        return {
            "effective_n_ctx": self.get_effective_n_ctx(),
            "context_bank_budget": b.context_bank_budget,
            "vision_frame_budget": b.vision_frame_budget,
            "max_active_vision_frames": b.max_active_vision_frames,
            "vision_ttl_seconds": b.vision_ttl_seconds,
            "safety_margin": b.safety_margin,
        }

    def get_effective_n_ctx(self) -> int:
        """The prompt cap: config max_input_tokens (a cost cap, not the model's 1M limit)."""
        return min(self.config.max_input_tokens, self.budget.max_n_ctx)

    def count_text_tokens(self, text: str, add_bos: bool = False) -> int:
        """Exact count from messages.count_tokens (a network call), LRU-cached by SHA-256.

        add_bos is accepted for compatibility and has no effect. If the API call fails,
        returns an estimate, which is not cached.
        """
        if not text:
            return 0
        key = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._budget_lock:
            hit = self._token_cache.get(key)
            if hit is not None:
                self._token_cache.move_to_end(key)
                return hit
        try:
            count = int(self.client.messages.count_tokens(
                model=self.config.model_for("chat"),
                messages=[{"role": "user", "content": text}],
            ).input_tokens)
        except Exception as e:
            log.warning("count_tokens failed (%s); using an estimate", map_error(e))
            return estimate_text_tokens(text)
        with self._budget_lock:
            self._token_cache[key] = count
            self._token_cache.move_to_end(key)
            while len(self._token_cache) > TOKEN_CACHE_SIZE:
                self._token_cache.popitem(last=False)
        return count

    def _message_tokens(self, message: dict[str, Any], exact: bool) -> int:
        """Tokens for one message: framing + text + an estimate per image. exact=False makes no API call."""
        count = self.count_text_tokens if exact else (lambda t, add_bos=False: estimate_text_tokens(t))
        total = self.budget.message_overhead
        content = message.get("content", "")
        if isinstance(content, str):
            total += count(content)
        elif isinstance(content, list):
            for part in content:
                if self._is_image_part(part):
                    total += self.budget.estimated_tokens_per_image
                elif isinstance(part, dict) and part.get("type") == "text":
                    total += count(str(part.get("text") or ""))
                elif isinstance(part, str):
                    total += count(part)
        elif content is not None:
            total += count(json.dumps(content, default=str))
        return total

    def count_message_tokens(self, message: dict[str, Any]) -> int:
        """Exact tokens for one chat message (images estimated). Cached on the message as _cached_tokens."""
        if "_cached_tokens" in message and not self._message_has_image(message):
            return int(message["_cached_tokens"])
        total = self._message_tokens(message, exact=True)
        if not self._message_has_image(message):
            message["_cached_tokens"] = total
        return total

    # --- Context Bank ('M' key) ---

    def add_to_context_bank(self, filename: str, content: str) -> dict[str, Any]:
        """Measures an uploaded file and enforces the Context Bank ceiling."""
        formatted = f"--- FILE: {filename} ---\n{content}\n--- END FILE: {filename} ---\n"
        file_tokens = self.count_text_tokens(formatted)
        with self._budget_lock:
            budget = self.budget.context_bank_budget
            current = sum(item.token_count for k, item in self._context_bank.items() if k != filename)
            if current + file_tokens > budget:
                remaining = max(0, budget - current)
                return {
                    "accepted": False,
                    "filename": filename,
                    "file_tokens": file_tokens,
                    "total_bank_tokens": current,
                    "budget": budget,
                    "message": (
                        f"Rejected '{filename}' ({file_tokens:,} tokens): exceeds remaining "
                        f"Context Bank budget ({remaining:,} / {budget:,} tokens)."
                    ),
                }
            self._context_bank[filename] = ContextBankItem(filename=filename, content=formatted, token_count=file_tokens)
            new_total = current + file_tokens
        return {
            "accepted": True,
            "filename": filename,
            "file_tokens": file_tokens,
            "total_bank_tokens": new_total,
            "budget": budget,
            "message": f"Loaded '{filename}' ({file_tokens:,} tokens). Context Bank: {new_total:,} / {budget:,} tokens.",
        }

    def remove_from_context_bank(self, filename: str) -> bool:
        with self._budget_lock:
            return self._context_bank.pop(filename, None) is not None

    def clear_context_bank(self) -> dict[str, Any]:
        with self._budget_lock:
            self._context_bank.clear()
        return {"cleared": True, "total_bank_tokens": 0}

    def get_context_bank_status(self) -> dict[str, Any]:
        with self._budget_lock:
            files = {k: v.token_count for k, v in self._context_bank.items()}
            budget = self.budget.context_bank_budget
        total = sum(files.values())
        return {
            "files": files,
            "total_bank_tokens": total,
            "budget": budget,
            "remaining_tokens": max(0, budget - total),
        }

    _BANK_HEADER = "[CONTEXT BANK - ACTIVE UPLOADED FILES]\n"
    _BANK_FOOTER = "\n[END CONTEXT BANK]"

    def _get_context_bank_block(self) -> tuple[str, int]:
        """(bank text, tokens). Files keep their upload order, so the cached block stays byte-stable."""
        with self._budget_lock:
            items = list(self._context_bank.values())
        if not items:
            return "", 0
        body = "\n".join(item.content for item in items)
        tokens = sum(item.token_count for item in items) + estimate_text_tokens(self._BANK_HEADER + self._BANK_FOOTER)
        return f"{self._BANK_HEADER}{body}{self._BANK_FOOTER}", tokens

    # --- Turn-safe trimming ---

    def _budget_messages(
        self, messages: Any, requested_max_new_tokens: int, apply_vision_pruning: bool, exact: bool,
    ) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
        effective_n_ctx = self.get_effective_n_ctx()
        normalized = cm.normalize(messages)
        working = self.prune_ephemeral_vision_frames(normalized) if apply_vision_pruning else normalized

        def tokens(m: dict[str, Any]) -> int:
            return self.count_message_tokens(m) if exact else self._message_tokens(m, exact=False)

        pinned = [dict(m) for m in working if m.get("role") in ("developer", "system")]
        turns = [dict(m) for m in working if m.get("role") not in ("developer", "system")]

        # The bank is not merged into the persona: to_claude sends it as its own cached block.
        _, bank_tokens = self._get_context_bank_block()
        pinned_tokens = sum(tokens(m) for m in pinned) + bank_tokens
        # Claude's output limit is separate from its input, so max_new_tokens doesn't shrink the prompt budget.
        history_budget = max(512, effective_n_ctx - self.budget.safety_margin - pinned_tokens)

        kept_rev: list[dict[str, Any]] = []
        used = 0
        idx = len(turns) - 1
        if idx >= 0:  # the newest message is always kept
            used += tokens(turns[idx])
            kept_rev.append(turns[idx])
            idx -= 1
        while idx >= 0:  # then whole (user, assistant) pairs, newest first
            cur = turns[idx]
            if cur.get("role") in ("assistant", "model") and idx >= 1 and turns[idx - 1].get("role") == "user":
                pair = tokens(cur) + tokens(turns[idx - 1])
                if used + pair > history_budget:
                    break
                kept_rev += [cur, turns[idx - 1]]
                used += pair
                idx -= 2
            else:
                t = tokens(cur)
                if used + t > history_budget:
                    break
                kept_rev.append(cur)
                used += t
                idx -= 1
        kept = list(reversed(kept_rev))
        while len(kept) > 1 and kept[0].get("role") in ("assistant", "model"):
            used -= tokens(kept.pop(0))

        clean = [{k: v for k, v in m.items() if not str(k).startswith("_")} for m in pinned + kept]
        total_prompt = pinned_tokens + used
        telemetry = {
            "n_ctx": effective_n_ctx,
            "pinned_tokens": pinned_tokens,
            "context_bank_tokens": bank_tokens,
            "history_tokens": used,
            "total_prompt_tokens": total_prompt,
            "safe_max_new_tokens": max(16, int(requested_max_new_tokens)),
            "messages_kept": len(clean),
            "messages_dropped": max(0, len(working) - len(clean)),
        }
        return clean, telemetry["safe_max_new_tokens"], telemetry

    def prepare_budgeted_payload(
        self,
        messages: Any,
        requested_max_new_tokens: int,
        apply_vision_pruning: bool = True,
    ) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
        """
        1. Normalizes the messages and strips stale camera frames from past turns.
        2. Keeps system/developer messages and the Context Bank.
        3. Drops the oldest whole (user, assistant) pairs until the prompt fits max_input_tokens.
        Returns (messages, max_new_tokens, telemetry), as Gemma4Server does.

        Token counts are local estimates while the prompt is well under the cap, so ordinary
        requests make no extra API call. Near the cap they are exact (messages.count_tokens).
        """
        messages_out, max_new, telemetry = self._budget_messages(
            messages, requested_max_new_tokens, apply_vision_pruning, exact=False)
        if telemetry["total_prompt_tokens"] >= EXACT_COUNT_FRACTION * telemetry["n_ctx"] or telemetry["messages_dropped"]:
            messages_out, max_new, telemetry = self._budget_messages(
                messages, requested_max_new_tokens, apply_vision_pruning, exact=True)
        return messages_out, max_new, telemetry

    def get_token_telemetry(self, messages: Any, requested_max_new_tokens: int = 512) -> dict[str, int]:
        """Exact token counts for the client UI (uses messages.count_tokens, cached)."""
        _, _, telemetry = self._budget_messages(messages, requested_max_new_tokens, True, exact=True)
        return telemetry

    # =========================================================================
    # AUDIO: not supported (Steve, C7)
    # =========================================================================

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
        raise _unsupported("audio_inference", "audio")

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
        raise _unsupported("audio_input_inference", "audio")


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
