"""
Which model made a record: canonical names for what llama-server reports, and their rows in memory.models.
"""

from __future__ import annotations

import re
import threading
from pathlib import PurePosixPath
from typing import Optional

# First-sight trust by model size (billions of parameters, or Gemma's effective size). A judgement to start
# from, like the seeded rows; edit memory.models.trust to change it.
TRUST_BY_SIZE = ((1, 10), (3, 20), (6, 35), (15, 55), (28, 65), (1000, 75))
UNKNOWN_TRUST = 10


def parse_model(reported: str) -> dict:
    """'/models/gemma-4-E4B_q4_0-it.gguf' -> name 'gemma-4-e4b-it-q4_0', family 'gemma-4', size 'e4b', quant 'q4_0'.
    The same model under different file names gets one name; anything else keeps its own, lowercased."""
    reported = str(reported or "").replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    file_name = PurePosixPath(reported.replace("\\", "/")).name.strip()
    stem = re.sub(r"\.gguf$", "", file_name, flags=re.I).lower()
    quant = ""
    m = re.search(r"(?:^|[-_.])(i?q\d(?:_[a-z0-9]+)*|f16|f32|bf16)(?=$|[-_.])", stem)
    if m:
        quant = m[1]
    g = re.match(r"gemma[-_]?(\d+)[-_](e?\d+(?:\.\d+)?[bm])", stem)
    if g:
        family, size = f"gemma-{g[1]}", g[2]
        # the project's q4_0 files are the quantization-aware (QAT) builds, with or without "qat" in the name
        base = f"{family}-{size}" + ("-it" if re.search(r"(?:^|[-_])it(?:$|[-_])", stem) else "")
        name = base + (f"-{quant}" if quant else "")
    else:
        family, name = "", stem or "unknown"
        s = re.search(r"(?:^|[-_])(\d+(?:\.\d+)?[bm])(?=$|[-_])", stem)
        size = s[1] if s else ""
    return {"name": name, "family": family, "size": size, "quant": quant, "file_name": file_name,
            "trust": default_trust(size)}


def default_trust(size: str) -> int:
    m = re.fullmatch(r"e?(\d+(?:\.\d+)?)([bm])", size or "")
    if not m:
        return UNKNOWN_TRUST
    billions = float(m[1]) / (1000 if m[2] == "m" else 1)
    return next(t for limit, t in TRUST_BY_SIZE if billions <= limit)


class ModelRegistry:
    """Canonical model name -> memory.models.model_id, adding models the first time they are seen."""

    def __init__(self):
        self._lock = threading.Lock()
        self._ids: dict[str, int] = {}

    def id_for(self, conn, reported: Optional[str]) -> Optional[int]:
        if not reported or str(reported).strip().lower() in ("", "unknown"):
            return None
        with self._lock:
            if reported in self._ids:
                return self._ids[reported]
        p = parse_model(reported)
        conn.execute("INSERT INTO memory.models (name, family, size, quant, file_name, trust) "
                     "VALUES (%(name)s, %(family)s, %(size)s, %(quant)s, %(file_name)s, %(trust)s) "
                     "ON CONFLICT (name) DO UPDATE SET file_name = EXCLUDED.file_name "
                     "WHERE memory.models.file_name = ''", p)
        return conn.execute("SELECT model_id FROM memory.models WHERE name = %s", (p["name"],)).fetchone()["model_id"]

    def remember(self, reported: str, model_id: int) -> None:
        """Called once the transaction that used the id has committed."""
        with self._lock:
            self._ids[reported] = model_id
