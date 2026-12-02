"""
PromptAssembler: a session's timeline + the new input -> llama-server chat messages (design §5).

Layout (contract §4.2):
  1. developer  persona block: instructions, standing facts, traits, how to read the event lines.
                No timestamps, so it is byte-identical across calls and llama-server's prompt cache
                reuses it (finding F5).
  2..n          history, rendered from committed entries, strictly alternating user / assistant
                (consecutive user-side lines merge into one user message), so Gemma4Server's
                pair-wise trimmer and role guardrail work unchanged.
  n+1  user     [now ...], [scene ...], recalled memories, the new input, and this request's media.
                Raw media rides only on this message; history keeps the model's text rendering of it.

Pure functions of their inputs: no locks, no I/O.
"""

from __future__ import annotations

import contextvars
import json
import re
import time
from typing import Any, Iterable, Optional

import void_time

from .clean import without_event_lines
from .model import EntryKind, EntryStatus, SessionConfig, TimelineEntry

ASSISTANT_KINDS = (EntryKind.REPLY, EntryKind.TOOL_CALL)


# The person's time zone while one prompt is assembled (SessionConfig.timezone; blank = VOID_TIMEZONE, then the host).
# Before 2026-12-01 these used the host's zone, so a broker on a UTC cloud host told the model UTC times.
_ZONE: contextvars.ContextVar = contextvars.ContextVar("void_prompt_zone", default=None)


def clock(ts: float) -> str:
    """'22:26:05', in the person's zone: per-message times."""
    return void_time.clock_time(ts, _ZONE.get())


def stamp(ts: float) -> str:
    """'Tuesday, December 1, 2026, 10:26 PM EST', in the person's zone: the [now ...] line and recalled memories."""
    return void_time.stamp(ts, _ZONE.get())


class PromptAssembler:
    def __init__(self, event_guide: Optional[str] = None):
        self.event_guide = event_guide

    # ------------------------------------------------------------------ message 1
    def persona_block(self, config: SessionConfig) -> str:
        parts: list[str] = []
        instr = config.instructions
        if isinstance(instr, (dict, list)):
            parts.append(json.dumps(instr, indent=2, ensure_ascii=False))
        elif instr:
            parts.append(str(instr).strip())
        if config.facts:
            parts.append("Facts to keep in mind:\n" + "\n".join(f"- {f}" for f in config.facts))
        if config.traits:
            parts.append("Personality traits (0-100): " + ", ".join(f"{k} {v}" for k, v in config.traits.items()))
        parts.append(self.event_guide or (
            f"You are {config.assistant_name}. Earlier messages show the conversation as event lines in "
            "brackets: [name time] for what people said, [perception source time] for what you saw or "
            "heard, [document time], [tool result name status] and [notice source time] for events. The "
            "last message starts with [now ...], the current date and time. Answer only as "
            f"{config.assistant_name}, in plain words, and never write bracketed event lines yourself."
        ))
        return "\n\n".join(parts)

    # ------------------------------------------------------------------ history lines
    @staticmethod
    def render(entry: TimelineEntry) -> tuple[str, str]:
        """(role, text) for one committed entry: role is 'user' (user-side line) or 'assistant'."""
        t = clock(entry.observed_at)
        k = entry.kind
        if k is EntryKind.REPLY:
            text = without_event_lines(entry.text)
            if entry.status is EntryStatus.INTERRUPTED:
                text = f"{text} [interrupted]".strip()
            return "assistant", text
        if k is EntryKind.TOOL_CALL:
            return "assistant", entry.text
        if k is EntryKind.UTTERANCE:
            text = entry.meta.get("prompt_text") or entry.text      # condensed version of an oversized message
            return "user", f"[{entry.actor} {t}] {text}".rstrip()
        if k is EntryKind.PERCEPTION:
            return "user", f"[perception {entry.actor} {t}] {without_event_lines(entry.text)}".rstrip()
        if k is EntryKind.DOCUMENT:
            return "user", f"[document {t}] {entry.text}".rstrip()
        if k is EntryKind.TOOL_RESULT:
            name = entry.meta.get("function", entry.actor)
            status = entry.meta.get("status", "success")
            return "user", f"[tool result {name} {status}] {entry.text}".rstrip()
        return "user", f"[notice {entry.actor} {t}] {entry.text}".rstrip()   # NOTICE

    def history_messages(self, entries: Iterable[TimelineEntry]) -> list[dict]:
        msgs: list[dict] = []
        for e in entries:
            if not e.rendered:
                continue
            role, text = self.render(e)
            if not text:
                continue
            if msgs and msgs[-1]["role"] == role:
                msgs[-1]["content"] += "\n" + text
            else:
                msgs.append({"role": role, "content": text})
        return msgs

    # ------------------------------------------------------------------ the whole prompt
    def assemble(
        self,
        config: SessionConfig,
        entries: Iterable[TimelineEntry],
        new_lines: list[str],
        media_parts: Optional[list[dict]] = None,
        scene: Optional[dict] = None,
        recalled: Optional[list[TimelineEntry]] = None,
        memories: Optional[list[str]] = None,
        cut_off: Optional[TimelineEntry] = None,
        now: Optional[float] = None,
        persona: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """persona: a replacement for persona_block(config), e.g. its condensed version."""
        token = _ZONE.set(getattr(config, "timezone", "") or None)
        try:
            return self._assemble(config, entries, new_lines, media_parts, scene, recalled, memories, cut_off, now,
                                  persona)
        finally:
            _ZONE.reset(token)

    def _assemble(self, config, entries, new_lines, media_parts, scene, recalled, memories, cut_off, now, persona):
        now = void_time.timestamp() if now is None else now      # time-server corrected; never waits on the network
        messages: list[dict[str, Any]] = [{"role": "developer", "content": persona or self.persona_block(config)}]
        history = self.history_messages(entries)

        current: list[str] = []
        if history and history[-1]["role"] == "user":      # fold trailing user lines into message n+1
            current.append(history.pop()["content"])
        messages.extend(history)

        current.append(f"[now {stamp(now)}]")
        present = (scene or {}).get("present")
        if present:
            current.append("[scene] present: " + ", ".join(str(p) for p in present))
        if recalled:
            current.append("[recalled from earlier in this conversation]")
            for e in recalled:
                role, text = self.render(e)
                who = config.assistant_name if role == "assistant" else ""
                current.append(f"  {stamp(e.observed_at)} {who + ': ' if who else ''}{text}")
        if cut_off is not None:
            said = " ".join(cut_off.text.split())
            rest = " ".join(str(cut_off.meta.get("unspoken", "")).split())[:1500]
            begun = re.split(r"(?<=[.!?])\s+", said)[-1] if said and said[-1] not in ".!?" else ""    # the sentence it was cut in
            current.append(f"[notice] At {clock(cut_off.observed_at)} {config.assistant_name} was interrupted"
                           + (f' after saying "{said[-300:]}"' if said else " before saying anything")
                           + f'. Nobody has heard the rest, which was: "{rest}" If you are asked what you were saying, or told '
                           f'to go on, say exactly this, word for word, without rewording it: "{(begun + " " + rest).strip()}" '
                           "Otherwise answer what is said now and leave it out.")
        if memories:
            current.append("[long-term memory: what you remember about this, documents included. Use it only if it answers "
                           "what is said now, as something you simply know; don't mention this list]")
            current.extend("  " + " ".join(m.split())[:600] for m in memories)
        current.extend(line for line in new_lines if line)

        text = "\n".join(current)
        if media_parts:
            messages.append({"role": "user", "content": [{"type": "text", "text": text}, *media_parts]})
        else:
            messages.append({"role": "user", "content": text})
        return messages
