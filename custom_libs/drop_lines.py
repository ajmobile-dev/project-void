"""What v6 says on screen when a file is dropped: a random line from documents/drop_lines.json, never one of the last
few. Only shown, never sent to the broker: what is stored in the timeline, the model imitates. Never raises."""

import json
import os
import random
import time
from collections import deque
from datetime import datetime, timedelta

SALTY_FROM = 30          # aggression


def human_size(n: int) -> str:
    size = float(max(0, n))
    for unit in ("bytes", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def clock(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%I:%M %p").lstrip("0")


class DropLines:
    def __init__(self, path: str, rng: random.Random | None = None, remember: int = 6):
        self.path, self.rng, self.recent = path, rng or random.Random(), deque(maxlen=remember)

    def pick(self, name: str, size: int, user: str, aggression: float = 0, kind: str = "") -> str:
        """kind: "big" or "unreadable"; otherwise a name without an extension gets the "nameless" lines, if there are any.
        "" when the file of lines is missing, broken or empty."""
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = json.load(f)
            if not kind and not os.path.splitext(name)[1] and lines.get("nameless"):
                kind = "nameless"
            pool = list(lines[kind] if kind else lines["any"] + lines.get("salty" if aggression >= SALTY_FROM else "sweet", []))
            choice = self.rng.choice([x for x in pool if x not in self.recent] or
                                     [x for x in pool if x not in list(self.recent)[-1:]] or pool)
            self.recent.append(choice)
            now = time.time()
            nap = (datetime.fromtimestamp(now) + timedelta(minutes=self.rng.randint(5, 50))).timestamp()
            for slot, value in {"{size}": human_size(size), "{user}": user, "{time}": clock(now), "{nap}": clock(nap),
                                "{name}": name}.items():         # the file name last: its own braces stay as they are
                choice = choice.replace(slot, value)
            return choice
        except Exception as e:
            print(f"[drop lines] {type(e).__name__}: {e}", flush=True)
            return ""


def sniff(path: str) -> str | None:
    """The media type of a picture or a PDF by its first bytes, for a name that doesn't tell; None for anything else."""
    with open(path, "rb") as f:
        head = f.read(16)
    for start, mime in ((b"%PDF", "application/pdf"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
                        (b"GIF8", "image/gif")):
        if head.startswith(start):
            return mime
    return "image/webp" if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else None
