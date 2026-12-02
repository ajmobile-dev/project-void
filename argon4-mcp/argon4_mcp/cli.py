"""CLI entrypoint for argon4-mcp (serve, exec, debug, webview, news, weather, doctor)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from .bridge import ShellBridge
from .config import load_workspace_config
from .debugger import ShellDebugger
from .google_bridge import GoogleServicesBridge
from .protocol import JsonRpcServer
from .webview import ChromeWebviewRenderer, detect_chrome_binary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="argon4-mcp",
        description="Argon-4 MCP shell bridge, stdin/stdout debugger, Google bridge, and local Chrome webview CLI.",
    )
    parser.add_argument("--config", default=None, help="Path to session_config.json")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    sub.add_parser("serve", help="Run JSON-RPC 2.0 MCP server over stdin/stdout.")

    exec_p = sub.add_parser("exec", help="Execute a bash command and emit structured JSON.")
    exec_p.add_argument("command", help="Bash command to execute")
    exec_p.add_argument("--dry-run", action="store_true", help="Syntax-check with bash -n only")
    exec_p.add_argument("--stdin", default="", help="Optional stdin payload")

    dbg_p = sub.add_parser("debug", help="Step-through safety check, syntax validation, and failure diagnostics.")
    dbg_p.add_argument("command", help="Bash command to debug")

    view_p = sub.add_parser("webview", help="Render model output inside locally installed Chrome (--app mode).")
    view_p.add_argument("--title", default="Argon-4 Model Output")
    view_p.add_argument("--summary", default="Interactive shell output rendered via local Chrome.")
    view_p.add_argument("--command", required=True, help="Shell command to display")

    news_p = sub.add_parser("news", help="Fetch Google News RSS items via custom_libs.")
    news_p.add_argument("--query", default=None, help="Search query")
    news_p.add_argument("--topic", default="TECHNOLOGY", help="Topic name")
    news_p.add_argument("--max-items", type=int, default=5)

    weather_p = sub.add_parser("weather", help="Fetch live weather via custom_libs.")
    weather_p.add_argument("city", help="City name, e.g. 'New York, NY'")
    weather_p.add_argument("--units", default="IMPERIAL", choices=["IMPERIAL", "METRIC"])

    sub.add_parser("doctor", help="Verify shell, Python, Chrome, Google keys, and custom_libs availability.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_workspace_config(args.config)

    if args.subcommand == "serve":
        server = JsonRpcServer(config)
        asyncio.run(server.serve_stdio())
        return 0

    bridge = ShellBridge(
        shell=config.default_shell,
        cwd=config.working_directory if Path(config.working_directory).exists() else None,
        timeout_seconds=config.timeout_seconds,
    )
    debugger = ShellDebugger(
        bridge,
        sandbox_mode=config.sandbox_mode,
        allowed_commands=config.allowed_commands,
    )
    google = GoogleServicesBridge(config)

    if args.subcommand == "exec":
        report = asyncio.run(debugger.validate_and_run(args.command, stdin_text=args.stdin, dry_run=args.dry_run))
        print(json.dumps(report.to_dict(), indent=2))
        if report.blocked or not report.syntax_valid:
            return 126
        return report.execution.exit_code if report.execution else 1

    if args.subcommand == "debug":
        report = asyncio.run(debugger.validate_and_run(args.command))
        print(json.dumps(report.to_dict(), indent=2))
        return 0 if (not report.blocked and report.execution and report.execution.exit_code == 0) else 1

    if args.subcommand == "webview":
        renderer = ChromeWebviewRenderer(config.chrome, bridge, debugger)
        info = renderer.launch_app_window(
            title=args.title,
            summary=args.summary,
            command=args.command,
        )
        print(json.dumps(info, indent=2))
        if info.get("launched"):
            try:
                input("Chrome webview active. Press Enter to close loopback bridge...\n")
            except KeyboardInterrupt:
                pass
        return 0 if info.get("launched") else 1

    if args.subcommand == "news":
        print(json.dumps(google.fetch_news(query=args.query, topic=args.topic, max_items=args.max_items), indent=2))
        return 0

    if args.subcommand == "weather":
        print(json.dumps(google.fetch_weather(city=args.city, units=args.units), indent=2))
        return 0

    if args.subcommand == "doctor":
        chrome_bin = detect_chrome_binary(config.chrome.binary_path)
        print(
            json.dumps(
                {
                    "python": sys.version.split()[0],
                    "active_session": config.active_session,
                    "working_directory": config.working_directory,
                    "default_shell": config.default_shell,
                    "sandbox_mode": config.sandbox_mode,
                    "chrome_detected": chrome_bin,
                    "chrome_app_mode": config.chrome.app_mode,
                    "google_bridge": google.status(),
                },
                indent=2,
            )
        )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
