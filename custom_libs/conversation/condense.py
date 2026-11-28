"""
Condenser: fits text that is too big for the context window by having the model streamline it, map-reduce
style, while keeping its intended effect (Andy, 2026-11-28).

  map     the text is split at paragraph, line or sentence boundaries into chunks that fit comfortably,
          and each chunk is rewritten compactly: every instruction, request, rule, name, number and piece
          of data the message depends on is kept; repetition, filler and decoration go.
  reduce  the condensed chunks are joined; if the result is still over the target, the same pass runs on
          it again (at most `max_rounds` times). Only as a last resort is the text cut, with a marker.

Two modes with their own instructions: "instructions" (a persona / system prompt: keep the rules and
their effect, in the same voice) and "input" (a user's or a client's message: keep what is asked and
everything it depends on). The session keeps the original text in the timeline; only the prompt uses
the condensed version (entry.meta["prompt_text"]), and a condensed persona is cached so the prompt-cache
prefix stays stable.
"""

from __future__ import annotations

import re
from typing import Optional

INSTRUCTION_PROMPT = (
    "You streamline instructions for an AI assistant. Rewrite the text below as compactly as possible while "
    "keeping its full intended effect: every rule, requirement, constraint, priority, name, number, format and "
    "tone instruction must survive, with the same meaning and strength. Remove repetition, filler, examples "
    "that only repeat a rule, and decoration. Keep the same voice and point of view. Output only the "
    "rewritten text, with no preamble."
)
INPUT_PROMPT = (
    "You condense one part of a long message from {who}. Rewrite it as compactly as possible while keeping "
    "its intended effect: every instruction, question and request, and all facts, names, numbers, quotes, "
    "code and data that the request depends on. Remove repetition, filler and decoration. Do not answer or "
    "comment on the message; output only the condensed text, with no preamble."
)


def split_chunks(text: str, max_tokens: int, count) -> list[str]:
    """Splits at paragraph, then line, then sentence, then word boundaries into pieces of <= max_tokens."""
    def pieces(t: str, level: int) -> list[str]:
        if count(t) <= max_tokens or level > 3:
            return [t]
        sep = [r"\n\s*\n", r"\n", r"(?<=[.!?;])\s+", r"\s+"][level]
        parts = [p for p in re.split(sep, t) if p.strip()]
        if len(parts) <= 1:
            return pieces(t, level + 1)
        out, cur = [], ""
        joiner = ["\n\n", "\n", " ", " "][level]
        for p in parts:
            cand = f"{cur}{joiner}{p}" if cur else p
            if count(cand) <= max_tokens:
                cur = cand
            else:
                if cur:
                    out.append(cur)
                if count(p) > max_tokens:
                    out.extend(pieces(p, level + 1))
                    cur = ""
                else:
                    cur = p
        if cur:
            out.append(cur)
        return out
    return pieces(text, 0)


class Condenser:
    def __init__(self, gateway, chunk_fraction: float = 0.25, max_rounds: int = 3, timeout: float = 300.0):
        self.gateway = gateway
        self.chunk_fraction = chunk_fraction
        self.max_rounds = max_rounds
        self.timeout = timeout

    def count(self, text: str) -> int:
        return int(self.gateway.count_tokens(text))

    def _condense_chunk(self, chunk: str, mode: str, who: str) -> str:
        system = INSTRUCTION_PROMPT if mode == "instructions" else INPUT_PROMPT.format(who=who or "the user")
        n = self.count(chunk)
        out = self.gateway.complete([{"role": "developer", "content": system}, {"role": "user", "content": chunk}],
                                    max(64, int(n * 0.7)), "condense",
                                    {"temperature": 0.2, "top_p": 0.9, "penalties": "media"}, self.timeout)
        out = (out or "").strip()
        return out if out and self.count(out) < n else chunk       # never let a "condensed" chunk grow

    def fit(self, text: str, target_tokens: int, mode: str = "input", who: str = "") -> tuple[str, dict]:
        """Returns (text that fits target_tokens, info). info is {} when nothing had to change."""
        original = self.count(text)
        if original <= target_tokens:
            return text, {}
        chunk_tokens = max(256, min(target_tokens, int(self.gateway.context_tokens() * self.chunk_fraction)))
        current, rounds = text, 0
        while self.count(current) > target_tokens and rounds < self.max_rounds:
            rounds += 1
            chunks = split_chunks(current, chunk_tokens, self.count)
            condensed = [self._condense_chunk(c, mode, who) for c in chunks]          # map
            joined = "\n\n".join(condensed)                                            # reduce
            if self.count(joined) >= self.count(current):
                break                                                                  # no progress: stop
            current = joined
        truncated = False
        if self.count(current) > target_tokens:                                        # last resort
            keep = max(1, int(len(current) * target_tokens / max(1, self.count(current))) - 40)
            current = current[:keep].rstrip() + "\n[... condensed text cut to fit the context window]"
            truncated = True
        return current, {"from_tokens": original, "to_tokens": self.count(current), "rounds": rounds,
                         "mode": mode, "truncated": truncated}
