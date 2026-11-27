"""JSON Schema for service methods, built from their signatures and type hints.

``describe()`` and the LLM tool exporter both use this, so a method's
parameters are written once (in Python) and every consumer (Pyro5 clients,
FunctionGemma's tool list, MCP clients) sees the same contract.

Supported hints: str, int, float, bool, None, list[X], tuple[X, ...],
dict[str, X], X | Y, Optional[X], Literal[...], and Any (no constraint).
Parameters without a hint accept any JSON value. Parameters named with a
leading underscore, *args and **kwargs are not part of the contract.

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import inspect
import types
import typing
from typing import Any, Callable

_SIMPLE = {str: {"type": "string"}, int: {"type": "integer"}, float: {"type": "number"},
           bool: {"type": "boolean"}, type(None): {"type": "null"}, dict: {"type": "object"},
           list: {"type": "array"}, tuple: {"type": "array"},
           bytes: {"description": "bytes (raw, serpent dict or base64)"}}


def type_schema(hint: Any) -> dict:
    """JSON Schema fragment for one type hint."""
    if hint is inspect.Parameter.empty or hint is Any:
        return {}
    if hint in _SIMPLE:
        return dict(_SIMPLE[hint])
    origin = typing.get_origin(hint)
    args = typing.get_args(hint)
    if origin in (typing.Union, types.UnionType):
        options = [type_schema(a) for a in args]
        non_null = [o for o in options if o != {"type": "null"}]
        nullable = len(non_null) != len(options)
        if len(non_null) == 1:
            out = dict(non_null[0])
            if nullable and "type" in out and isinstance(out["type"], str):
                out["type"] = [out["type"], "null"]
            elif nullable:
                out = {"anyOf": [out, {"type": "null"}]}
            return out
        return {"anyOf": options}
    if origin is typing.Literal:
        values = list(args)
        out: dict = {"enum": values}
        kinds = {type(v) for v in values}
        if len(kinds) == 1 and next(iter(kinds)) in _SIMPLE:
            out.update(_SIMPLE[next(iter(kinds))])
        return out
    if origin in (list, set, frozenset, tuple):
        item = args[0] if args else Any
        out = {"type": "array"}
        if item is not Ellipsis and type_schema(item):
            out["items"] = type_schema(item)
        return out
    if origin is dict:
        out = {"type": "object"}
        if len(args) == 2 and type_schema(args[1]):
            out["additionalProperties"] = type_schema(args[1])
        return out
    return {}


def _resolved_hints(func: Callable) -> dict:
    target = inspect.unwrap(func)
    try:
        return typing.get_type_hints(target)
    except Exception:  # unresolvable forward references: fall back to raw annotations
        return dict(getattr(target, "__annotations__", {}))


def summary(func: Callable) -> str:
    doc = inspect.getdoc(inspect.unwrap(func)) or ""
    return doc.split("\n\n")[0].replace("\n", " ").strip()


def method_schema(func: Callable) -> dict:
    """{"type": "object", "properties": {...}, "required": [...]} for a method's parameters."""
    target = inspect.unwrap(func)
    hints = _resolved_hints(target)
    props: dict[str, dict] = {}
    required: list[str] = []
    for name, param in inspect.signature(target).parameters.items():
        if name in ("self", "cls") or name.startswith("_"):
            continue
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        prop = type_schema(hints.get(name, param.annotation))
        if param.default is inspect.Parameter.empty:
            required.append(name)
        elif _json_literal(param.default):
            prop["default"] = param.default
        props[name] = prop
    out = {"type": "object", "properties": props}
    if required:
        out["required"] = required
    return out


def _json_literal(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, (list, tuple)):
        return all(_json_literal(v) for v in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and _json_literal(v) for k, v in value.items())
    return False


def validate(arguments: dict, schema: dict) -> list[str]:
    """Light validation of call arguments: unknown names, missing required ones, basic JSON types."""
    problems = []
    props = schema.get("properties", {})
    for name in arguments:
        if name not in props:
            problems.append(f"unknown argument {name!r}")
    for name in schema.get("required", []):
        if name not in arguments:
            problems.append(f"missing required argument {name!r}")
    checks = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list,
              "object": dict, "null": type(None)}
    for name, value in arguments.items():
        expected = props.get(name, {}).get("type")
        if expected is None:
            continue
        kinds = expected if isinstance(expected, list) else [expected]
        ok = any(isinstance(value, checks[k]) and not (k in ("integer", "number") and isinstance(value, bool))
                 for k in kinds if k in checks)
        if not ok:
            problems.append(f"argument {name!r} should be {expected}")
    return problems
