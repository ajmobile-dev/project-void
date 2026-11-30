"""What a model must not say: the bracketed event lines of its own prompt, which small models copy into their answers
("[now 2026-11-30 04:45 EST]", 25 of 28 replies on E4B). Once stored, they are imitated, so they are removed before
speech, before storing, and from old entries when they are shown again."""

import re

_LABELS = ("now", "scene", "notice", "perception", "document", "tool result", "camera", "recalled", "long-term memory",
           "interrupted")
_EVENT = re.compile(r"\[(?:" + "|".join(_LABELS) + r")\b[^\]\n]*\]"
                    r"|\[[A-Za-z][\w .'-]{0,30} \d{1,2}:\d{2}(?::\d{2})?\]", re.I)
# A label the text stopped in the middle of ("... [inter", "... [now 2026-11-30 04:4"): only at the very end.
_STARTS = sorted({label[:n] for label in _LABELS for n in range(2, len(label))}, key=len, reverse=True)
_UNFINISHED = re.compile(r"(?:^|(?<=\s))\[(?:(?:" + "|".join(_LABELS) + r")(?:\s[^\]\n]{0,60})?|(?:" + "|".join(_STARTS) + r")"
                         r"|[A-Za-z][\w .'-]{0,30} \d{1,2}:(?:\d{0,2}|\d{2}:\d{0,2}))\s*\Z", re.I)


def without_event_lines(text: str) -> str:
    if "[" not in str(text or ""):
        return str(text or "")
    out = _UNFINISHED.sub("", _EVENT.sub("", text))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]{2,}", " ", out)).strip()
