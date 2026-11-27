#!/usr/bin/env python3
"""Pegasus as an MCP server: Claude Desktop, Claude Code or any MCP client can call the services.

    python -m pegasus.tooling.mcp_server                                   # read + write tools, in-process
    python -m pegasus.tooling.mcp_server --services weather,news,time,rag --max-risk read
    python -m pegasus.tooling.mcp_server --remote 127.0.0.1:5440            # call a running launcher

Claude Code registration (stdio):

    claude mcp add pegasus -- /python/.venv/bin/python -m pegasus.tooling.mcp_server --remote 127.0.0.1:5440

Every tool carries MCP annotations from the risk policy (readOnlyHint,
destructiveHint, idempotentHint, openWorldHint), so clients can ask the user
before anything that writes. Destructive tools are only listed with
``--max-risk destructive``, and even then each call must include
``confirm: true``. Results come back as JSON text plus structured content;
failures set ``isError`` with the coded message.

Built on the MCP Python SDK 2.x low-level ``Server`` (on_list_tools /
on_call_tool). Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pegasus.tooling.router import ToolRouter  # noqa: E402


def build_server(router: ToolRouter, name: str = "pegasus"):
    """An MCP low-level Server exposing the router's registry."""
    import anyio
    import mcp_types as types
    from mcp.server import Server

    def tool(spec) -> types.Tool:
        return types.Tool(
            name=spec.name, description=spec.description, input_schema=spec.parameters,
            annotations=types.ToolAnnotations(
                title=spec.name.replace("__", ": ").replace("_", " "), read_only_hint=spec.risk == "read",
                destructive_hint=spec.risk == "destructive", idempotent_hint=spec.idempotent,
                open_world_hint=spec.open_world))

    tools = [tool(s) for s in sorted(router.registry.values(), key=lambda s: s.name)]

    async def on_list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def on_call_tool(ctx, params) -> types.CallToolResult:
        outcome = await anyio.to_thread.run_sync(router.call, params.name, dict(params.arguments or {}))
        text = json.dumps(outcome.get("result") if outcome["ok"] else outcome, default=str, indent=1)
        structured = outcome if isinstance(outcome, dict) else {"result": outcome}
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)],
                                    structured_content=json.loads(json.dumps(structured, default=str)),
                                    is_error=not outcome["ok"])

    return Server(name, version="3.0", instructions=(
        "Pegasus utility services for Project Void. Tools are named <service>__<method>. "
        "Tools marked destructive need confirm=true and should only be called after the user agrees."),
        on_list_tools=on_list_tools, on_call_tool=on_call_tool)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--services", help="comma-separated service names (default: all)")
    parser.add_argument("--max-risk", choices=["read", "write", "destructive"], default="write")
    parser.add_argument("--remote", help="host:port of a running launcher (default: in-process services)")
    args = parser.parse_args(argv)
    services = [s.strip() for s in args.services.split(",")] if args.services else None
    router = ToolRouter(services, args.max_risk, remote=args.remote)
    server = build_server(router)

    import anyio
    from mcp.server.stdio import stdio_server

    async def run() -> None:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())

    anyio.run(run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
