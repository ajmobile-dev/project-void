"""
Interrupted speech (Andy, 2026-11-30): what a reply was going to say when it was cut off is kept in its meta as
"unspoken", with "was_revisited": False. It is offered to the model when the user asks for it
(or memory finds it by topic), and becomes True when a later reply has really said it. Pure functions; the bookkeeping is in session.py.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

REVISITED_SHARE = 0.6       # of the unspoken words, in their order, must be in the later reply
RUN = 3                     # only runs of this many words count: "the", "and I" match anywhere

_GO_ON = r"(go on|go ahead|carry on|keep going|keep talking|continue|proceed|resume)"
_ASKS = re.compile(
    r"\b(what|where) (were|was) (you|we)\b.{0,40}\b(say|saying|tell|telling|talking|going|getting)\b"
    r"|\bwhere (were we|did (we|you) (leave|stop))\b|\bwhat (was|is|were) (the rest|that you)\b|\b(tell|give) me the rest\b|\bthe rest of (it|that|what you)\b"
    r"|\byou were (saying|telling|about to|going to|in the middle|talking)\b|\b(what|as) you were saying\b"
    r"|\bi(?:'ve| have| had)? (?:just |didn't mean to )?(cut|interrupt|interrupted) you\b|\b(cut|interrupted|interrupting|cutting) you( off| short)?\b|\bi stopped you\b"
    r"|\b(sorry|apologi[sz]e).{0,30}\binterrupt|\bpick up where you\b|\bwhat else were you\b"
    r"|\bfinish (what you|that (thought|sentence|point)|your (thought|sentence|point|answer|story)|up what)\b"
    # a bare "go on": a few words, and nothing after it that would make it another sentence ("go on a diet")
    r"|^\W*(?:(?:so|ok|okay|sorry|yes|yeah|no|please|and|well|alright|all right|anyway|now|um|uh|you can|void|alba|\w+ing)\W+){0,4}" + _GO_ON +
    r"(?!\s+(?:a|an|the|to|with|and|my|your|this|that|for|in|on|about)\b)(?:\W+(?:please|then|now|i'm listening|i am listening|alba|void|sorry|talking|speaking|from there))*\W*$",
    re.I)


def asks_to_resume(text: str) -> bool:
    """Is the user asking for what was cut off? Decides whether interrupted speech is put in front of the model."""
    return bool(_ASKS.search(" ".join(str(text or "").replace("’", "'").split())))


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:['’][^\W_]+)?", str(text or "").lower())


def share_said(unspoken: str, reply: str) -> float:
    """How much of `unspoken` (0 to 1) the reply says, in the same words and order."""
    a, b = _words(unspoken), _words(reply)
    if not a:
        return 0.0
    need = min(RUN, len(a))
    blocks = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return sum(m.size for m in blocks if m.size >= need) / len(a)


def was_said(unspoken: str, reply: str) -> bool:
    return share_said(unspoken, reply) >= REVISITED_SHARE
