"""Line-delimited JSON-RPC 2.0 protocol over stdin/stdout for MCP and CLI integration."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from .bridge import ShellBridge
from .config import WorkspaceConfig
from .debugger import ShellDebugger
from .google_bridge import GoogleServicesBridge
from .webview import ChromeWebviewRenderer, render_output_html

TOOLS_MANIFEST: list[dict[str, Any]] = [
    {
        "name": "bash_exec",
        "description": "Validate and execute a bash command with sandbox/safety checks and separated stdin/stdout/stderr capture.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Bash command to execute."},
                "stdin": {"type": "string", "description": "Optional stdin text."},
                "dry_run": {"type": "boolean", "description": "If true, syntax-check only (bash -n)."},
                "allow_warnings": {"type": "boolean", "description": "Override safety warnings when not in strict_allowlist."},
            },
            "required": ["command"],
        },
    },
    {
        "name": "bash_dry_run",
        "description": "Run bash -n syntax validation, pipeline splitting, and safety/sandbox inspection without executing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Bash command to validate."},
            },
            "required": ["command"],
        },
    },
    {
        "name": "debug_diagnose_failure",
        "description": "Build a structured diagnostic prompt for a failed shell command.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "exit_code": {"type": "integer"},
                "stderr": {"type": "string"},
                "stdout": {"type": "string"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "ai_diagnose_failure",
        "description": "Use Google GenAI (with local LLM fallback) to diagnose and repair a failed bash command.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "exit_code": {"type": "integer"},
                "stderr": {"type": "string"},
                "stdout": {"type": "string"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "google_news",
        "description": "Fetch Google News RSS headlines by search query or topic via project-void custom_libs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (takes precedence over topic)."},
                "topic": {"type": "string", "description": "Topic: WORLD, NATION, BUSINESS, TECHNOLOGY, ENTERTAINMENT, SPORTS, SCIENCE, HEALTH."},
                "max_items": {"type": "integer", "description": "Maximum number of items (1-25, default 5)."},
            },
        },
    },
    {
        "name": "google_weather",
        "description": "Fetch live weather conditions for a city via Google Geocoding + Weather API v1.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "City name, e.g. 'New York, NY'."},
                "units": {"type": "string", "enum": ["IMPERIAL", "METRIC"], "description": "Unit system (default IMPERIAL)."},
            },
            "required": ["city"],
        },
    },
    {
        "name": "render_chrome_webview",
        "description": "Render and optionally launch command output in local Chrome --app webview.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "command": {"type": "string"},
                "launch": {"type": "boolean"},
                "thinking_steps": {"type": "array", "items": {"type": "string"}},
                "parameters": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["command"],
        },
    },
]


class JsonRpcServer:
    """Reads newline-delimited JSON-RPC 2.0 requests from stdin and emits responses on stdout."""

    def __init__(self, config: WorkspaceConfig) -> None:
        self.config = config
        self.bridge = ShellBridge(
            shell=config.default_shell,
            cwd=config.working_directory if Path(config.working_directory).exists() else None,
            timeout_seconds=config.timeout_seconds,
        )
        self.debugger = ShellDebugger(
            self.bridge,
            sandbox_mode=config.sandbox_mode,
            allowed_commands=config.allowed_commands,
        )
        self.webview = ChromeWebviewRenderer(config.chrome, self.bridge, self.debugger)
        self.google = GoogleServicesBridge(config)

    async def handle_request(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        method = str(payload.get("method", ""))
        params = payload.get("params") or {}

        # JSON-RPC 2.0 / MCP notifications carry no id and MUST NOT receive a response.
        if "id" not in payload or method.startswith("notifications/"):
            return None

        req_id = payload.get("id")

        try:
            if method == "initialize":
                return self._ok(
                    req_id,
                    {
                        "protocolVersion": "2024-11-05",
                        "serverInfo": {"name": "argon4-mcp", "version": "0.5.0"},
                        "capabilities": {"tools": {}},
                    },
                )
            if method == "ping":
                return self._ok(req_id, {})
            if method == "tools/list":
                return self._ok(req_id, {"tools": TOOLS_MANIFEST})
            if method == "tools/call":
                tool_name = str(params.get("name", ""))
                arguments = params.get("arguments") or {}
                result, is_error = await self._dispatch_tool(tool_name, arguments)
                return self._ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                        "structuredContent": result,
                        "isError": is_error,
                    },
                )

            return self._err(req_id, -32601, f"Unknown method: {method}")
        except Exception as exc:  # noqa: BLE001
            return self._err(req_id, -32000, str(exc))

    async def _dispatch_tool(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        if name == "bash_exec":
            report = await self.debugger.validate_and_run(
                str(args.get("command", "")),
                stdin_text=str(args.get("stdin", "")),
                dry_run=bool(args.get("dry_run", False)),
                allow_warnings=bool(args.get("allow_warnings", False)),
            )
            data = report.to_dict()
            is_err = report.blocked or not report.syntax_valid or (
                report.execution is not None and report.execution.exit_code != 0
            )
            return data, is_err

        if name == "bash_dry_run":
            report = await self.debugger.validate_and_run(str(args.get("command", "")), dry_run=True)
            return report.to_dict(), not report.syntax_valid

        if name == "debug_diagnose_failure":
            return (
                {
                    "diagnostic_prompt": (
                        f"Command: {args.get('command', '')}\n"
                        f"Exit Code: {args.get('exit_code', 1)}\n"
                        f"STDERR: {args.get('stderr', '')}\n"
                        f"STDOUT: {args.get('stdout', '')}"
                    )
                },
                False,
            )

        if name == "ai_diagnose_failure":
            result = await asyncio.to_thread(
                self.google.diagnose_failure,
                command=str(args.get("command", "")),
                exit_code=int(args.get("exit_code", 1)),
                stderr=str(args.get("stderr", "")),
                stdout=str(args.get("stdout", "")),
            )
            return result, False

        if name == "google_news":
            result = await asyncio.to_thread(
                self.google.fetch_news,
                query=args.get("query"),
                topic=args.get("topic"),
                max_items=int(args.get("max_items", 5)),
            )
            return result, False

        if name == "google_weather":
            result = await asyncio.to_thread(
                self.google.fetch_weather,
                city=str(args.get("city", "")),
                units=str(args.get("units", "IMPERIAL")),
            )
            return result, False

        if name == "render_chrome_webview":
            if args.get("launch", True):
                res = self.webview.launch_app_window(
                    title=str(args.get("title", "Argon-4 Model Output")),
                    summary=str(args.get("summary", "")),
                    command=str(args.get("command", "")),
                    thinking_steps=list(args.get("thinking_steps", [])),
                    parameters=list(args.get("parameters", [])),
                )
                return res, not bool(res.get("launched", False))
            return (
                {
                    "html": render_output_html(
                        title=str(args.get("title", "Argon-4 Model Output")),
                        summary=str(args.get("summary", "")),
                        command=str(args.get("command", "")),
                    )
                },
                False,
            )

        raise ValueError(f"Unsupported tool: {name}")

    async def serve_stdio(self) -> None:
        """Continuously read JSON-RPC lines from stdin and flush JSON lines to stdout."""
        loop = asyncio.get_running_loop()
        while True:
            raw_line = await loop.run_in_executor(None, sys.stdin.readline)
            if not raw_line:
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
                response = await self.handle_request(request)
            except json.JSONDecodeError as exc:
                response = self._err(None, -32700, f"Invalid JSON: {exc}")
            if response is not None:
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()

    @staticmethod
    def _ok(req_id: Any, result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}
