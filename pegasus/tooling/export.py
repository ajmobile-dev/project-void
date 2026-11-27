#!/usr/bin/env python3
"""Export the tool registry for every kind of caller (write once, call anywhere).

    python -m pegasus.tooling.export --format openai --services weather,news,time > tools.json
    python -m pegasus.tooling.export --format mcp --max-risk read
    python -m pegasus.tooling.export --format pylib --services weather,time,news --out ai_function_lib/pegasus_tools.py

* ``openai``: function-calling definitions ({"type": "function", "function": {...}}), the format
  Gemma 4, FunctionGemma and the old _llama_message_templates.py used.
* ``mcp``: MCP tool definitions (name, description, inputSchema, annotations).
* ``pylib``: a generated Python module of plain functions that return JSON strings, for
  ai_function_lib/ (the Gemma servers load functions by name), plus a ``TOOLS`` list
  with their definitions. The functions call Pegasus through ToolRouter, in-process
  or over Pyro5 when ``PEGASUS_TOOLS_REMOTE=host:port`` is set.

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import argparse
import json
import keyword
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pegasus.tooling.registry import ToolSpec, build_registry  # noqa: E402


def to_openai_tools(specs) -> list[dict]:
    return [{"type": "function", "function": {"name": s.name, "description": s.description,
                                              "parameters": s.parameters}} for s in specs]


def to_mcp_tools(specs) -> list[dict]:
    return [{"name": s.name, "description": s.description, "inputSchema": s.parameters,
             "annotations": {"title": s.name.replace("__", ": ").replace("_", " "),
                             "readOnlyHint": s.risk == "read", "destructiveHint": s.risk == "destructive",
                             "idempotentHint": s.idempotent, "openWorldHint": s.open_world}} for s in specs]


_PY_TYPES = {"string": "str", "integer": "int", "number": "float", "boolean": "bool", "array": "list",
             "object": "dict"}


def _py_type(prop: dict) -> str:
    kind = prop.get("type")
    if isinstance(kind, list):
        names = [_PY_TYPES.get(k, "object") for k in kind if k != "null"]
        base = names[0] if len(names) == 1 else "object"
        return f"{base} | None" if "null" in kind else base
    return _PY_TYPES.get(kind, "object") if kind else "object"


def _render_function(spec: ToolSpec) -> str:
    props = spec.parameters.get("properties", {})
    required = set(spec.parameters.get("required", []))
    params, call_args = [], []
    for name in [p for p in props if p in required] + [p for p in props if p not in required]:
        if not name.isidentifier() or keyword.iskeyword(name):
            continue
        hint = _py_type(props[name])
        hint = "object" if hint.startswith("object") else hint
        if name in required:
            params.append(f"{name}: {hint}")
        else:
            default = props[name].get("default")
            params.append(f"{name}: {hint} = {default!r}" if "default" in props[name] else f"{name}: {hint} = None")
        call_args.append(f"{name!r}: {name}")
    doc = spec.description.replace('"""', "'''").replace("\\", "\\\\")
    body = "{" + ", ".join(call_args) + "}"
    sig = ", ".join(params)
    return (f"def {spec.name}({sig}) -> str:\n"
            f'    """{doc}"""\n'
            f"    return _call({spec.name!r}, {body})\n")


def generate_function_lib(specs) -> str:
    specs = list(specs)
    header = '''"""Pegasus tools as plain functions returning JSON strings (generated; do not edit).

Regenerate with:  python -m pegasus.tooling.export --format pylib --out <this file>
Set PEGASUS_TOOLS_REMOTE=host:port to call a running launcher instead of in-process services.
Destructive tools are refused unless called with confirm=True.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.environ.get("PEGASUS_HOME", "/python"))

from pegasus.tooling.router import ToolRouter  # noqa: E402

_ROUTER = None


def _call(name: str, arguments: dict) -> str:
    global _ROUTER
    if _ROUTER is None:
        _ROUTER = ToolRouter(services=SERVICES)
    return _ROUTER.call_json(name, {k: v for k, v in arguments.items() if v is not None})

'''
    services = sorted({s.service for s in specs})
    parts = [header, f"SERVICES = {services!r}\n\n"]
    parts.append("TOOLS = json.loads(" + repr(json.dumps(to_openai_tools(specs))) + ")\n\n")
    for spec in specs:
        parts.append("\n" + _render_function(spec))
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--format", choices=["openai", "mcp", "pylib", "full"], default="openai")
    parser.add_argument("--services", help="comma-separated service names (default: all)")
    parser.add_argument("--max-risk", choices=["read", "write", "destructive"], default="write")
    parser.add_argument("--out", help="file to write (default: stdout)")
    args = parser.parse_args(argv)
    services = [s.strip() for s in args.services.split(",")] if args.services else None
    specs = list(build_registry(services, args.max_risk).values())
    if args.format == "pylib":
        text = generate_function_lib(specs)
    elif args.format == "mcp":
        text = json.dumps(to_mcp_tools(specs), indent=2)
    elif args.format == "full":
        text = json.dumps([s.as_dict() for s in specs], indent=2)
    else:
        text = json.dumps(to_openai_tools(specs), indent=2)
    if args.out:
        pathlib.Path(args.out).write_text(text + ("\n" if not text.endswith("\n") else ""), encoding="utf-8")
        print(f"{len(specs)} tools -> {args.out}", file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
