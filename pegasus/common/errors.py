"""Error codes shared by every service.

Errors stay ordinary Python exceptions (ValueError, PermissionError,
RuntimeError...) so Pyro5 can re-raise them on any client, and their message
starts with a bracketed code that callers and LLM tool routers can match:

    raise error("needs_gpu", "4-bit QLoRA needs CUDA")
    # RuntimeError("[needs_gpu] 4-bit QLoRA needs CUDA")

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import re

#: code -> exception class used when raising it
CODES: dict[str, type[Exception]] = {
    "bad_argument": ValueError,
    "bad_identifier": ValueError,
    "bad_dataset": ValueError,
    "bad_tokenizer": ValueError,
    "bad_init": RuntimeError,
    "not_found": FileNotFoundError,
    "path_not_allowed": PermissionError,
    "url_not_allowed": PermissionError,
    "needs_gpu": RuntimeError,
    "insufficient_vram": RuntimeError,
    "insufficient_ram": RuntimeError,
    "missing_dependency": RuntimeError,
    "no_model_loaded": RuntimeError,
    "unknown_adapter": KeyError,
    "unknown_job": KeyError,
    "unknown_tool": KeyError,
    "needs_confirmation": PermissionError,
    "gate_failed": RuntimeError,
}

_CODE_RE = re.compile(r"^\[([a-z_]+)\]")


def error(code: str, message: str) -> Exception:
    """Build (not raise) the exception for ``code`` with a ``[code] message`` text."""
    cls = CODES.get(code, RuntimeError)
    return cls(f"[{code}] {message}")


def error_code(exc: BaseException | str) -> str | None:
    """The bracketed code at the start of an exception message, if any."""
    text = exc if isinstance(exc, str) else (exc.args[0] if exc.args and isinstance(exc.args[0], str) else str(exc))
    match = _CODE_RE.match(text.strip())
    return match.group(1) if match else None
