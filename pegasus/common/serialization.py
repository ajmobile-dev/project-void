"""Serialization helpers shared by every Beck Gold Standard service.

Everything a service method takes or returns must survive Pyro5's default
serpent serializer. Serpent handles str, int, float, bool, None, list, tuple
and dict (with string keys). It turns ``bytes`` into
``{"data": "<base64>", "encoding": "base64"}``, which is why every bytes
argument goes through ``unwrap_pyro_bytes`` first (the same convention as the
Void broker).

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import base64
import datetime as _dt
import enum
import functools
import math
import pathlib
from typing import Any, Callable

JSON_SCALARS = (str, int, bool, type(None))


def unwrap_pyro_bytes(value: Any) -> bytes:
    """Return raw bytes from whatever a Pyro5 client sent.

    Accepts real ``bytes``/``bytearray``/``memoryview``, the serpent wrapper
    ``{"data": ..., "encoding": "base64"}``, or a plain base64 string.
    """
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, dict) and value.get("encoding") == "base64" and "data" in value:
        return base64.b64decode(value["data"])
    if isinstance(value, str):
        return base64.b64decode(value, validate=True)
    raise TypeError(f"expected bytes or a base64 payload, got {type(value).__name__}")


def wrap_bytes(data: bytes) -> dict:
    """Encode bytes the same way serpent does, so JSON clients can read them too."""
    return {"data": base64.b64encode(data).decode("ascii"), "encoding": "base64"}


def to_jsonable(value: Any) -> Any:
    """Convert a value into plain JSON-compatible data, or raise TypeError.

    Handles the types that leaked through the old scripts' Pyro5 methods
    (``type`` objects, ``pathlib.Path``, numpy scalars and arrays, datasets
    ``Features``) and refuses anything else, so a non-serializable return value
    fails loudly in tests instead of silently on a remote client.
    """
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, JSON_SCALARS):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return wrap_bytes(bytes(value))
    if isinstance(value, pathlib.PurePath):
        return str(value)
    if isinstance(value, enum.Enum):
        return to_jsonable(value.value)
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.isoformat()
    if isinstance(value, type):
        return value.__name__
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in value]
    # numpy / torch scalars and arrays, without importing either library
    if hasattr(value, "tolist") and callable(value.tolist):
        return to_jsonable(value.tolist())
    if hasattr(value, "item") and callable(value.item):
        return to_jsonable(value.item())
    raise TypeError(f"value of type {type(value).__name__} is not JSON/serpent serializable")


RISKS = ("read", "write", "destructive")


def service_method(func: Callable | None = None, *, risk: str | None = None, open_world: bool | None = None,
                   idempotent: bool | None = None) -> Callable:
    """Decorator for exposed methods: guarantees a serializable return value.

    Usable bare (``@service_method``) or with tool metadata for the LLM tool
    exporter (``@service_method(risk="destructive", open_world=True)``):

    * ``risk``: "read" (no side effects), "write" (creates or changes data)
      or "destructive" (deletes data, spends money, controls devices). When
      omitted the exporter infers it from the method name and the policy
      table in ``pegasus.tooling.policy``.
    * ``open_world``: the method talks to systems outside this host.
    * ``idempotent``: repeating the call has no extra effect.
    """
    if risk is not None and risk not in RISKS:
        raise ValueError(f"[bad_argument] risk must be one of {RISKS}")

    def decorate(f: Callable) -> Callable:
        @functools.wraps(f)
        def wrapper(*args, **kwargs):
            return to_jsonable(f(*args, **kwargs))

        wrapper.__beck_service_method__ = True
        wrapper.__pegasus_tool__ = {"risk": risk, "open_world": open_world, "idempotent": idempotent}
        return wrapper

    return decorate(func) if func is not None else decorate
