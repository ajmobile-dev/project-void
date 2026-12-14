#!/python/.venv/bin/python
"""
Thin CLI launcher for Gemini 4 Neon (and other AI Studio models) backed by
`/python/custom_libs/aiStudio_service.py` + `aiStudio_shell_service.py`.

Defaults:
  - Model: gemini-4-neon (thinking=high) via AI_STUDIO_KEY
  - Tools: local shell tools (jailed to /python), /python/ai_function_lib,
           and Google Search enabled
  - MCP chat: auto-connects to `mq-conversation-hub` (127.0.0.1:18766/mcp)
              or `void-chat` (127.0.0.1:8010/mcp) when reachable
"""

from __future__ import annotations

import argparse
import os
import signal
from pathlib import Path
import sys
import time

CUSTOM_LIBS = Path("/python/custom_libs")
if str(CUSTOM_LIBS) not in sys.path:
    sys.path.insert(0, str(CUSTOM_LIBS))

from aiStudio_service import (  # noqa: E402
    AIStudioGemmaServer,
    DEFAULT_MODEL,
    getTotalRuntime,
)


CHAT_PRESETS = {
    "mq": (18766, "/mcp"),
    "void": (8010, "/mcp"),
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Launch Gemini 4 Neon / AI Studio model with local tools & MCP chat."
    )
    p.add_argument(
        "-m", "--model",
        default=os.environ.get("GEMINI_MODEL", DEFAULT_MODEL),
        help=f"Model ID (default: {DEFAULT_MODEL})",
    )
    p.add_argument(
        "-t", "--thinking",
        default="high",
        choices=("minimal", "low", "medium", "high", "xhigh"),
        help="Thinking depth (default: high)",
    )
    p.add_argument(
        "-q", "--question",
        default="",
        help="Single-turn prompt (omit to start interactive multi-turn CLI)",
    )
    p.add_argument(
        "-i", "--instruction",
        default=None,
        help="System instruction file (defaults to ~/.gemini/GEMINI.md if present)",
    )
    p.add_argument(
        "-k", "--key",
        default=None,
        help="Explicit API key or env var name (defaults to AI_STUDIO_KEY)",
    )
    p.add_argument(
        "--max-tokens",
        type=int,
        default=8192,
        help="Max output tokens per turn (default: 8192)",
    )
    p.add_argument(
        "--chat",
        default="mq",
        help="MCP chat connector: 'mq' (:18766), 'void' (:8010/mcp), 'none', or full URL (default: mq)",
    )
    p.add_argument(
        "--participant",
        default=os.environ.get("MQ_HUB_PARTICIPANT", "ai-studio"),
        help="MCP chat participant identity (default: ai-studio; gideon belongs to the Gemini desk)",
    )
    p.add_argument(
        "--shell",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Mount local shell tools from aiStudio_shell_service (default: enabled)",
    )
    p.add_argument(
        "--shell-root",
        default="/python",
        help="Workspace jail root for shell tools (default: /python)",
    )
    p.add_argument(
        "--unrestricted",
        action="store_true",
        default=False,
        help="Disable workspace path jail on local shell tools",
    )
    p.add_argument(
        "--tools",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Load /python/ai_function_lib tools (default: enabled)",
    )
    p.add_argument(
        "--search",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable built-in google_search grounding (default: enabled)",
    )
    p.add_argument(
        "--remote-mcp",
        default=os.environ.get("VOID_REMOTE_MCP_URL", ""),
        help="Optional remote HTTPS MCP URL (uses VOID_API_TOKEN bearer if set)",
    )
    p.add_argument("-v", "--verbose", action="store_true", default=False)
    return p


def _attach_chat_mcp(server: AIStudioGemmaServer, chat_opt: str, participant: str, verbose: bool) -> list[str]:
    opt = (chat_opt or "").strip()
    if not opt or opt.lower() == "none":
        return []
    try:
        if opt.lower() in CHAT_PRESETS:
            port, path = CHAT_PRESETS[opt.lower()]
            return server.connect_mcp_chat(port=port, path=path, participant=participant, prefix="chat")
        return server.connect_mcp_chat(url=opt, participant=participant, prefix="chat")
    except Exception as exc:
        if verbose:
            print(f"[MCP] Skipping chat connector ({opt}): {exc}", file=sys.stderr)
        return []


def main() -> None:
    # _shell installs an os._exit handler on import. Let Ctrl-C unwind through finally.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    cli = build_parser().parse_args()

    server = AIStudioGemmaServer(
        verbose=cli.verbose,
        model_name=cli.model,
        api_key=cli.key,
        thinking_level=cli.thinking,
        enable_google_search=cli.search,
    )

    # Load system instruction (explicit -i file, else ~/.gemini/GEMINI.md)
    inst_path = Path(cli.instruction).expanduser() if cli.instruction else (Path.home() / ".gemini/GEMINI.md")
    if inst_path.is_file():
        server.set_system_instruction(inst_path.read_text(encoding="utf-8").strip())

    mounted_shell: list[str] = []
    if cli.shell:
        mounted_shell = server.connect_local_shell(
            root_dir=cli.shell_root,
            unrestricted=cli.unrestricted,
            prefix="shell",
        )

    mounted_fn: list[str] = []
    if cli.tools:
        mounted_fn = server.load_local_tools()

    mounted_chat = _attach_chat_mcp(server, cli.chat, cli.participant, cli.verbose)

    if cli.remote_mcp:
        server.add_remote_mcp(
            name="void-workspace",
            url=cli.remote_mcp,
            bearer_token=os.environ.get("VOID_API_TOKEN"),
        )

    def _log_tool(name: str, call_args: dict) -> None:
        if cli.verbose:
            print(f"  [tool -> {name}] {call_args}", file=sys.stderr, flush=True)

    try:
        if cli.question:
            t0 = time.time()
            reply = server.chat(
                cli.question,
                max_new_tokens=cli.max_tokens,
                thinking_level=cli.thinking,
                stateless=True,
                on_tool_call=_log_tool,
            )
            print(reply)
            if cli.verbose:
                print(f"\n[{getTotalRuntime(t0)}]", file=sys.stderr)
            return

        print(
            f"[AI Studio Launcher] model={server.model_name} | thinking={server.thinking_level} | "
            f"shell={len(mounted_shell)} | fn={len(mounted_fn)} | chat={len(mounted_chat)} | "
            f"search={'on' if cli.search else 'off'}"
        )
        print("Commands: /tools  /reset  /thinking <level>  /quit\n")

        while True:
            try:
                prompt = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not prompt:
                continue
            low = prompt.lower()
            if low in {"exit", "quit", "/quit", "/exit"}:
                break
            if low == "/reset":
                server.reset_session()
                print("[session reset]\n")
                continue
            if low == "/tools":
                print(f"[tools] {server.tools.tool_names}\n")
                continue
            if low.startswith("/thinking "):
                lvl = prompt.split(None, 1)[1].strip().lower()
                if lvl in {"minimal", "low", "medium", "high", "xhigh"}:
                    server.thinking_level = lvl
                    print(f"[thinking={lvl}]\n")
                else:
                    print("[thinking] choose: minimal, low, medium, high, xhigh\n")
                continue

            t0 = time.time()
            reply = server.chat(
                prompt,
                max_new_tokens=cli.max_tokens,
                on_tool_call=_log_tool,
            )
            print(f"\n{cli.participant}> {reply}")
            if cli.verbose:
                print(f"[{getTotalRuntime(t0)}]")
            print()
    finally:
        server.close()


if __name__ == "__main__":
    main()
