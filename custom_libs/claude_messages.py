"""
Pure helpers for claude_server.py: request translation, response shaping and
sentence chunking. No network calls and no SDK imports, so they can be unit
tested on their own.

Design: docs/architecture/2026-11-26-claude-server.md (Jules), sections 4 and 5.
Author: Sam. Several helpers are copied from gemma4_server.py on purpose,
because importing that module runs its argparse.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
from typing import Any, Generator, Iterator, Optional

log = logging.getLogger("claude_server")

CACHE = {"type": "ephemeral"}
SUPPORTED_IMAGE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp")
PAD_FIRST = "(conversation continues)"
PAD_LAST = "Please continue."


def unwrap_pyro_bytes(payload: Any) -> bytes:
    """Unwraps Pyro5/serpent base64 dicts into raw bytes (copy of gemma4_server's helper)."""
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    if isinstance(payload, dict) and "data" in payload:
        data = payload["data"]
        return base64.b64decode(data) if isinstance(data, str) else bytes(data)
    import serpent

    return serpent.tobytes(payload)


# =============================================================================
# MessageTranslator
# =============================================================================


def normalize(messages: Any) -> list[dict[str, Any]]:
    """Flattens strings, JSON strings, envelope dicts or nested lists into list[dict].

    Copied from Gemma4Server._normalize_messages_list, so both servers accept
    exactly the same inputs.
    """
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


def sniff_image_type(data: bytes) -> Optional[str]:
    """Media type from magic bytes, or None if it isn't a type Claude accepts."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_block(image: Any, media_type: Optional[str] = None) -> dict:
    """One Claude image block from raw bytes, a serpent-wrapped dict, a data URI or an https URL."""
    if isinstance(image, str):
        if image.startswith(("http://", "https://")):
            return {"type": "image", "source": {"type": "url", "url": image}}
        if image.startswith("data:"):
            header, _, payload = image.partition(",")
            declared = header[5:].split(";", 1)[0].lower()
            try:
                raw = base64.b64decode(payload, validate=False)
            except (binascii.Error, ValueError) as e:
                raise ValueError(f"[BadRequest] image data URI is not valid base64: {e}") from e
            media_type = media_type or sniff_image_type(raw) or declared
            image = raw
        else:
            raise ValueError("[BadRequest] image string must be a data: URI or an http(s) URL")
    raw = unwrap_pyro_bytes(image)
    media_type = media_type or sniff_image_type(raw)
    if media_type == "image/jpg":
        media_type = "image/jpeg"
    if media_type not in SUPPORTED_IMAGE_TYPES:
        raise ValueError(f"[ModalityUnsupported] image type {media_type!r}; Claude takes JPEG, PNG, GIF or WebP")
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": base64.standard_b64encode(raw).decode("ascii")},
    }


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _part_to_block(part: Any) -> Optional[dict]:
    """One OpenAI-style content part -> one Claude block, or None to drop it."""
    if isinstance(part, str):
        return {"type": "text", "text": part} if part.strip() else None
    if not isinstance(part, dict):
        return {"type": "text", "text": _as_text(part)}

    ptype = part.get("type")
    if ptype == "text":
        text = str(part.get("text") or "")
        return {"type": "text", "text": text} if text.strip() else None
    if ptype == "image_url":
        url_field = part.get("image_url")
        url = url_field.get("url") if isinstance(url_field, dict) else url_field
        url = str(url or "")
        if url.startswith("data:") and not url[5:].lower().startswith("image/"):
            log.warning("dropping a non-image data URI (%s); Claude has no audio or video input", url[5:30])
            return None
        try:
            return image_block(url)
        except ValueError as e:
            log.warning("dropping an image part: %s", e)
            return None
    if ptype in ("input_audio", "audio", "audio_url", "video", "video_url"):
        log.warning("dropping a %s part; Claude has no audio or video input", ptype)
        return None
    if ptype in ("image", "document"):
        return dict(part)  # already a Claude block
    return {"type": "text", "text": _as_text(part)}


def _content_blocks(content: Any) -> list[dict]:
    if content is None:
        return []
    if isinstance(content, list):
        blocks = [_part_to_block(p) for p in content]
        return [b for b in blocks if b is not None]
    block = _part_to_block(content if isinstance(content, str) else _as_text(content))
    return [block] if block else []


def _system_text(content: Any) -> str:
    if isinstance(content, list):
        texts = []
        for p in content:
            if isinstance(p, dict) and p.get("type") == "text":
                texts.append(str(p.get("text") or ""))
            elif isinstance(p, str):
                texts.append(p)
            elif isinstance(p, dict) and p.get("type") == "image_url":
                log.warning("dropping an image inside a system message; send images in a user message")
            else:
                texts.append(_as_text(p))
        return "\n".join(t for t in texts if t.strip())
    return _as_text(content) if content is not None else ""


_ROLE_MAP = {"assistant": "assistant", "model": "assistant", "user": "user"}


def to_claude(messages: Any, context_bank: str = "") -> tuple[list[dict], list[dict]]:
    """Client messages -> (system blocks, Claude messages). Pure and order-preserving.

    - system / developer messages become top-level system blocks. The first one
      (the persona) and the context bank carry cache_control; later ones don't.
    - keys starting with "_" (e.g. _timestamp) are removed.
    - audio and video parts are dropped; images become image blocks.
    - consecutive same-role messages are merged and empty ones removed.
    - the first message is always user, and so is the last (prefill is a 400).
    """
    system_parts: list[str] = []
    turns: list[dict] = []

    for msg in normalize(messages):
        msg = {k: v for k, v in msg.items() if not str(k).startswith("_")}
        role = str(msg.get("role") or "user").lower()
        if role in ("system", "developer"):
            text = _system_text(msg.get("content"))
            if text.strip():
                system_parts.append(text)
            continue
        if role == "tool":
            name = msg.get("name") or msg.get("tool_call_id") or "tool"
            content = f"[tool result {name}] {_as_text(msg.get('content'))}"
            role = "user"
        else:
            content = msg.get("content")
            role = _ROLE_MAP.get(role, "user")
        blocks = _content_blocks(content)
        if not blocks:
            continue
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": blocks})

    if not turns or turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": [{"type": "text", "text": PAD_FIRST}]})
    if turns[-1]["role"] != "user":
        turns.append({"role": "user", "content": [{"type": "text", "text": PAD_LAST}]})

    system: list[dict] = []
    if system_parts:
        system.append({"type": "text", "text": system_parts[0], "cache_control": dict(CACHE)})
    if context_bank and context_bank.strip():
        system.append({"type": "text", "text": context_bank, "cache_control": dict(CACHE)})
    for extra in system_parts[1:]:
        system.append({"type": "text", "text": extra})
    return system, turns


# =============================================================================
# ResponseAdapter
# =============================================================================

_FINISH = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
    "pause_turn": "stop",
}


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def finish_reason(stop_reason: Optional[str]) -> Optional[str]:
    return _FINISH.get(stop_reason or "", "stop") if stop_reason else None


def text_of(message: Any) -> str:
    """All text blocks joined; thinking, fallback and tool blocks are never shown."""
    if _get(message, "stop_reason") == "refusal":
        return ""
    parts = [str(_get(b, "text") or "") for b in (_get(message, "content") or []) if _get(b, "type") == "text"]
    return "".join(parts)


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    for attr in ("to_dict", "model_dump"):
        fn = getattr(value, attr, None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                pass
    return str(value)


def usage_dict(usage: Any) -> dict[str, int]:
    inp = int(_get(usage, "input_tokens") or 0)
    read = int(_get(usage, "cache_read_input_tokens") or 0)
    write = int(_get(usage, "cache_creation_input_tokens") or 0)
    out = int(_get(usage, "output_tokens") or 0)
    prompt = inp + read + write
    return {
        "prompt_tokens": prompt,
        "completion_tokens": out,
        "total_tokens": prompt + out,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": write,
    }


def to_chat_completion(message: Any) -> dict:
    """Claude Message -> OpenAI chat.completion dict (same shape Gemma4Server returns)."""
    stop = _get(message, "stop_reason")
    return {
        "id": _get(message, "id") or "",
        "object": "chat.completion",
        "model": _get(message, "model") or "",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text_of(message)},
                "finish_reason": finish_reason(stop) or "stop",
            }
        ],
        "usage": usage_dict(_get(message, "usage")),
        "claude": {
            "stop_reason": stop,
            "stop_details": _plain(_get(message, "stop_details")),
            "request_id": _get(message, "_request_id") or "",
        },
    }


def chunk(text: Optional[str], model: str = "", msg_id: str = "", finish: Optional[str] = None) -> dict:
    """One OpenAI-style chat.completion.chunk dict, for stream=True callers."""
    delta = {"content": text} if text else {}
    return {
        "id": msg_id,
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


# =============================================================================
# SentenceChunker (copied from Gemma4Server._sentence_chunks)
# =============================================================================

ABBREVIATIONS = {
    "mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.", "vs.",
    "etc.", "e.g.", "i.e.", "fig.", "inc.", "ltd.", "co.", "corp.",
    "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.", "sep.",
    "sept.", "oct.", "nov.", "dec.", "py.", "v.",
}
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def sentence_chunks(token_gen: Iterator[str], min_sentence_chars: int = 18) -> Generator[tuple[str, str], None, None]:
    """Yields ("token", delta) for every delta and ("sentence", text) at sentence boundaries."""
    buffer = ""
    for token_delta in token_gen:
        yield "token", token_delta
        buffer += token_delta

        parts = SENTENCE_SPLIT_RE.split(buffer)
        if len(parts) <= 1:
            continue

        assembled = ""
        for segment in parts[:-1]:
            candidate = f"{assembled} {segment}".strip() if assembled else segment.strip()
            last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""

            if len(candidate) < min_sentence_chars or last_word in ABBREVIATIONS:
                assembled = candidate
            else:
                yield "sentence", candidate
                assembled = ""

        tail = parts[-1]
        buffer = f"{assembled} {tail}".lstrip() if assembled else tail

    final_tail = buffer.strip()
    if final_tail:
        yield "sentence", final_tail
