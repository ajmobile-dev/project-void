#!/python/.venv/bin/python
"""
Local Bash & Filesystem Tooling / Stdio MCP Server for Project Void.

Three ways to use this module:
  1. In-process with `aiStudio_service.py`:
       server.connect_local_shell(root_dir="/python")
  2. Standalone MCP stdio server (uses official `mcp.server.MCPServer` SDK v2
     when installed, falling back to spec-compliant JSON-RPC 2.0 stdio):
       /python/.venv/bin/python /python/custom_libs/aiStudio_shell_service.py --serve-mcp
  3. Direct shell-enabled Gemini 4 Neon CLI session:
       /python/.venv/bin/python /python/custom_libs/aiStudio_shell_service.py --interactive
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
from pathlib import Path
import platform
import random
import re
import signal
import socket
import subprocess
import sys
import time
from typing import Any, Optional

# Never write logs to stdout (stdio MCP reserves stdout for JSON-RPC frames)
logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="[%(name)s] %(levelname)s %(message)s")
logger = logging.getLogger("aistudio.shell")

ENV_PROFILE_PATH = "/etc/profile.d/ajmobile_env.sh"
DEFAULT_WORKSPACE_ROOT = "/python"
_MAX_BASH_OUTPUT_CHARS = 32_000


def _load_host_env_profile(profile_path: str = ENV_PROFILE_PATH) -> None:
    """Ensures keys defined in /etc/profile.d/ajmobile_env.sh are loaded even in non-interactive shells."""
    try:
        p = Path(profile_path)
        if not p.is_file():
            return
        export_re = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = export_re.match(stripped)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            os.environ.setdefault(key, val)
    except Exception:
        pass


_load_host_env_profile()


# =============================================================================
# STATEFUL LOCAL SHELL EXECUTOR (With Optional Workspace Path Jail)
# =============================================================================
class LocalShellSession:
    """Persistent bash working-directory & file toolkit with optional root jailing."""

    def __init__(self, root_dir: Optional[str] = DEFAULT_WORKSPACE_ROOT):
        self.root: Optional[Path] = Path(root_dir).expanduser().resolve() if root_dir else None
        if self.root is not None and self.root.is_dir():
            self.cwd: Path = self.root
        else:
            self.cwd = Path.cwd().resolve()

    def _resolve_path(self, raw_path: str) -> Path:
        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute():
            candidate = self.cwd / candidate
        resolved = candidate.resolve()
        if self.root is not None:
            if resolved != self.root and self.root not in resolved.parents:
                raise PermissionError(f"Access denied: '{raw_path}' resolves outside {self.root}")
        return resolved

    def run_bash_command(
        self,
        command: str,
        working_directory: str = "",
        timeout_seconds: int = 120,
    ) -> str:
        """Executes a command in /bin/bash and tracks persistent working directory changes."""
        if working_directory.strip():
            target_cwd = self._resolve_path(working_directory.strip())
            if not target_cwd.is_dir():
                return json.dumps({"error": f"Working directory not found: {target_cwd}"}, indent=2)
        else:
            target_cwd = self.cwd

        timeout_seconds = max(1, min(int(timeout_seconds or 120), 600))
        pwd_sentinel = f"__MCP_PWD_SENTINEL_{random.randint(100000, 999999)}__"
        wrapped_cmd = (
            f"{command}\n"
            f"__mcp_exit=$?\n"
            f"printf '\\n{pwd_sentinel}:%s\\n' \"$(pwd)\"\n"
            f"exit $__mcp_exit"
        )

        t0 = time.time()
        proc: Optional[subprocess.Popen[str]] = None
        try:
            proc = subprocess.Popen(
                ["/bin/bash", "-c", wrapped_cmd],
                cwd=str(target_cwd),
                env=os.environ.copy(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                start_new_session=True,
            )
            stdout_raw, stderr_raw = proc.communicate(timeout=timeout_seconds)
            exit_code = proc.returncode

            marker_prefix = f"{pwd_sentinel}:"
            cleaned_lines: list[str] = []
            for line in (stdout_raw or "").splitlines():
                if line.startswith(marker_prefix):
                    new_cwd_str = line[len(marker_prefix):].strip()
                    if new_cwd_str:
                        new_cwd = Path(new_cwd_str).resolve()
                        if new_cwd.is_dir():
                            if self.root is None or new_cwd == self.root or self.root in new_cwd.parents:
                                self.cwd = new_cwd
                else:
                    cleaned_lines.append(line)
            stdout_clean = "\n".join(cleaned_lines).strip()
            stderr_clean = (stderr_raw or "").strip()

        except subprocess.TimeoutExpired:
            if proc is not None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except Exception:
                        pass
            stdout_clean = ""
            stderr_clean = f"Command timed out after {timeout_seconds}s."
            exit_code = 124
        except Exception as exc:
            stdout_clean = ""
            stderr_clean = f"{type(exc).__name__}: {exc}"
            exit_code = 1

        if len(stdout_clean) > _MAX_BASH_OUTPUT_CHARS:
            stdout_clean = (
                stdout_clean[: _MAX_BASH_OUTPUT_CHARS // 2]
                + "\n\n... [ middle truncated ] ...\n\n"
                + stdout_clean[-_MAX_BASH_OUTPUT_CHARS // 2 :]
            )
        if len(stderr_clean) > _MAX_BASH_OUTPUT_CHARS:
            stderr_clean = stderr_clean[-_MAX_BASH_OUTPUT_CHARS:]

        return json.dumps(
            {
                "command": command,
                "exit_code": exit_code,
                "cwd": str(self.cwd),
                "duration_sec": round(time.time() - t0, 3),
                "stdout": stdout_clean,
                "stderr": stderr_clean,
            },
            indent=2,
        )

    def read_local_file(self, file_path: str, max_bytes: int = 65536) -> str:
        """Reads UTF-8 text content from a file within the allowed workspace."""
        try:
            resolved = self._resolve_path(file_path)
            if not resolved.is_file():
                return json.dumps({"error": f"File not found: {resolved}"})
            raw = resolved.read_bytes()
            limit = max(1, min(int(max_bytes or 65536), 512_000))
            return json.dumps(
                {
                    "path": str(resolved),
                    "size_bytes": len(raw),
                    "truncated": len(raw) > limit,
                    "content": raw[:limit].decode("utf-8", errors="replace"),
                },
                indent=2,
            )
        except Exception as exc:
            return json.dumps({"error": f"{type(exc).__name__}: {exc}"})

    def write_local_file(
        self,
        file_path: str,
        content: str,
        append: bool = False,
        backup: bool = True,
    ) -> str:
        """Writes or appends UTF-8 text content to a file, optionally creating a .bak copy first."""
        try:
            resolved = self._resolve_path(file_path)
            resolved.parent.mkdir(parents=True, exist_ok=True)
            if backup and not append and resolved.exists():
                resolved.with_name(f"{resolved.name}.bak").write_bytes(resolved.read_bytes())
            mode = "a" if append else "w"
            with open(resolved, mode, encoding="utf-8") as f:
                f.write(content)
            return json.dumps(
                {
                    "status": "success",
                    "path": str(resolved),
                    "mode": "append" if append else "overwrite",
                    "bytes_written": len(content.encode("utf-8")),
                },
                indent=2,
            )
        except Exception as exc:
            return json.dumps({"error": f"{type(exc).__name__}: {exc}"})

    def get_shell_environment(self) -> str:
        """Returns active local bash shell and host metadata."""
        return json.dumps(
            {
                "user": getpass.getuser(),
                "hostname": socket.gethostname(),
                "cwd": str(self.cwd),
                "workspace_root": str(self.root) if self.root else None,
                "platform": platform.platform(),
                "python_executable": sys.executable,
                "shell": os.environ.get("SHELL", "/bin/bash"),
            },
            indent=2,
        )


# =============================================================================
# TOOL SCHEMA & IN-PROCESS REGISTRATION FOR `aiStudio_service.ToolRegistry`
# =============================================================================
LOCAL_SHELL_TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "run_bash_command",
        "description": (
            "Executes a command in /bin/bash and returns exit_code, stdout, stderr, "
            "and active cwd. Directory changes via `cd` persist across calls."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Bash command or pipeline to execute."},
                "working_directory": {"type": "string", "description": "Optional working directory."},
                "timeout_seconds": {"type": "integer", "description": "Max execution time in seconds (default 120)."},
            },
            "required": ["command"],
        },
    },
    {
        "name": "read_local_file",
        "description": "Reads UTF-8 text content from a file on the local filesystem.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Absolute or relative file path."},
                "max_bytes": {"type": "integer", "description": "Maximum bytes to read (default 65536)."},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "write_local_file",
        "description": "Writes or appends UTF-8 text content to a local file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Destination file path."},
                "content": {"type": "string", "description": "Text content to write."},
                "append": {"type": "boolean", "description": "Append instead of overwrite (default false)."},
                "backup": {"type": "boolean", "description": "Save a .bak copy before overwriting (default true)."},
            },
            "required": ["file_path", "content"],
        },
    },
    {
        "name": "get_shell_environment",
        "description": "Returns current user, hostname, cwd, workspace_root, OS platform, and shell path.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _dispatch_session_tool(
    session: LocalShellSession,
    name: str,
    arguments: Optional[dict[str, Any]] = None,
) -> str:
    args_dict = arguments or {}
    if name == "run_bash_command":
        return session.run_bash_command(
            command=str(args_dict.get("command", "")),
            working_directory=str(args_dict.get("working_directory", "")),
            timeout_seconds=int(args_dict.get("timeout_seconds", 120) or 120),
        )
    if name == "read_local_file":
        return session.read_local_file(
            file_path=str(args_dict.get("file_path", "")),
            max_bytes=int(args_dict.get("max_bytes", 65536) or 65536),
        )
    if name == "write_local_file":
        return session.write_local_file(
            file_path=str(args_dict.get("file_path", "")),
            content=str(args_dict.get("content", "")),
            append=bool(args_dict.get("append", False)),
            backup=bool(args_dict.get("backup", True)),
        )
    if name == "get_shell_environment":
        return session.get_shell_environment()
    raise ValueError(f"Unknown shell tool: {name}")


def register_shell_tools(
    registry: Any,
    *,
    root_dir: Optional[str] = DEFAULT_WORKSPACE_ROOT,
    prefix: str = "shell",
) -> list[str]:
    """Register all local shell tools directly into an `aiStudio_service.ToolRegistry`."""
    session = LocalShellSession(root_dir=root_dir)
    pfx = f"{prefix}__" if prefix else ""
    mounted: list[str] = []
    for spec in LOCAL_SHELL_TOOLS_SPEC:
        raw_name = spec["name"]
        exposed = f"{pfx}{raw_name}"
        registry.add_function(
            name=exposed,
            description=spec["description"],
            parameters=spec["inputSchema"],
            handler=lambda a, _s=session, _n=raw_name: _dispatch_session_tool(_s, _n, a),
        )
        mounted.append(exposed)
    return mounted


# =============================================================================
# STDIO MCP SERVER (Official `mcp` SDK v2 Primary + JSON-RPC 2.0 Fallback)
# =============================================================================
def _run_jsonrpc_stdio_mcp_server(session: LocalShellSession) -> None:
    """Spec-compliant MCP JSON-RPC 2.0 stdio fallback when `mcp` SDK is unavailable."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue

        method = msg.get("method", "")
        req_id = msg.get("id")
        if req_id is None:
            # Notifications (e.g. notifications/initialized) must not receive a response
            continue

        if method == "initialize":
            proto = (msg.get("params") or {}).get("protocolVersion") or "2025-11-25"
            resp: dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "aistudio-shell-mcp", "version": "2.0.0"},
                },
            }
        elif method == "ping":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": LOCAL_SHELL_TOOLS_SPEC}}
        elif method == "tools/call":
            params = msg.get("params") or {}
            tool_name = str(params.get("name", ""))
            tool_args = params.get("arguments") or {}
            try:
                output_text = _dispatch_session_tool(session, tool_name, tool_args)
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": output_text}],
                        "isError": False,
                    },
                }
            except Exception as exc:
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                        "isError": True,
                    },
                }
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }

        sys.stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
        sys.stdout.flush()


def serve_stdio_mcp(root_dir: Optional[str] = DEFAULT_WORKSPACE_ROOT) -> None:
    """Serve the local shell tools over stdio MCP (SDK v2 preferred, JSON-RPC fallback)."""
    session = LocalShellSession(root_dir=root_dir)
    try:
        from mcp.server import MCPServer
        from mcp.types import ToolAnnotations
    except ImportError:
        logger.info("mcp SDK not found; starting JSON-RPC 2.0 stdio fallback")
        _run_jsonrpc_stdio_mcp_server(session)
        return

    server = MCPServer("aistudio-shell-mcp", version="2.0.0")

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True))
    def run_bash_command(command: str, working_directory: str = "", timeout_seconds: int = 120) -> str:
        """Execute a bash command and return exit_code, stdout, stderr, and persistent cwd."""
        return session.run_bash_command(command, working_directory, timeout_seconds)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def read_local_file(file_path: str, max_bytes: int = 65536) -> str:
        """Read UTF-8 text content from a file within the workspace."""
        return session.read_local_file(file_path, max_bytes)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False))
    def write_local_file(file_path: str, content: str, append: bool = False, backup: bool = True) -> str:
        """Write or append UTF-8 text content to a file within the workspace."""
        return session.write_local_file(file_path, content, append, backup)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def get_shell_environment() -> str:
        """Return active user, hostname, cwd, workspace_root, OS platform, and shell path."""
        return session.get_shell_environment()

    logger.info("Starting aistudio-shell-mcp over stdio (root=%s)", session.root)
    server.run(transport="stdio")


# =============================================================================
# CLI ENTRYPOINT (Standalone Stdio MCP Server OR Shell-Enabled Gemini Session)
# =============================================================================
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Local Shell MCP Server & Shell-Enabled Gemini 4 Neon CLI"
    )
    parser.add_argument("--serve-mcp", action="store_true", help="Run as a stdio MCP server")
    parser.add_argument("--root", type=str, default=DEFAULT_WORKSPACE_ROOT, help="Workspace path jail root (default: /python)")
    parser.add_argument("--unrestricted", action="store_true", help="Disable workspace path jail (full host access)")
    parser.add_argument("-m", "--model", type=str, default=os.environ.get("GEMINI_MODEL", "gemini-4-neon"))
    parser.add_argument("-q", "--question", type=str, default="", help="One-shot prompt with shell tools attached")
    parser.add_argument("--thinking", type=str, default="high", choices=("minimal", "low", "medium", "high", "xhigh"))
    parser.add_argument("--mcp_chat_port", type=int, default=0, help="Optional loopback MCP chat port (e.g. 18766 or 8010)")
    parser.add_argument("--mcp_chat_path", type=str, default="/mcp")
    parser.add_argument("--mcp_participant", type=str, default=os.environ.get("MQ_HUB_PARTICIPANT", "ai-studio"))
    parser.add_argument("--google_search", action="store_true", default=False)
    parser.add_argument("--interactive", action="store_true", default=False, help="Start interactive shell-enabled Gemini session")
    parser.add_argument("--verbose", action="store_true", default=False)
    cli = parser.parse_args()

    effective_root = None if cli.unrestricted else cli.root

    if cli.serve_mcp:
        serve_stdio_mcp(root_dir=effective_root)
        return

    # Otherwise launch a Gemini session powered by `aiStudio_service` with shell tools mounted
    custom_libs_dir = str(Path(__file__).resolve().parent)
    if custom_libs_dir not in sys.path:
        sys.path.insert(0, custom_libs_dir)
    from aiStudio_service import AIStudioGemmaServer

    svc = AIStudioGemmaServer(
        verbose=cli.verbose,
        model_name=cli.model,
        thinking_level=cli.thinking,
        enable_google_search=cli.google_search,
    )
    mounted_shell = svc.connect_local_shell(root_dir=effective_root, unrestricted=cli.unrestricted)
    if cli.verbose:
        logger.info("Mounted shell tools: %s", mounted_shell)

    if cli.mcp_chat_port > 0:
        try:
            mounted_chat = svc.connect_mcp_chat(
                port=cli.mcp_chat_port,
                path=cli.mcp_chat_path,
                participant=cli.mcp_participant,
            )
            if cli.verbose:
                logger.info("Mounted MCP chat tools: %s", mounted_chat)
        except Exception as exc:
            logger.warning("Failed connecting MCP chat on port %d: %s", cli.mcp_chat_port, exc)

    gemini_md = Path.home() / ".gemini/GEMINI.md"
    if gemini_md.is_file():
        svc.set_system_instruction(gemini_md.read_text(encoding="utf-8"))

    try:
        if cli.question and not cli.interactive:
            print(svc.chat(cli.question, stateless=True))
        else:
            print(
                f"Shell-enabled {svc.model_name} ready (root={effective_root or 'UNRESTRICTED'}, "
                f"tools={svc.tools.tool_names}). Type 'exit' to quit.\n"
            )
            while True:
                try:
                    prompt = input("you> ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if not prompt or prompt.lower() in {"exit", "quit"}:
                    break
                reply = svc.chat(prompt)
                print(f"\n{cli.mcp_participant}> {reply}\n")
    finally:
        svc.close()


if __name__ == "__main__":
    main()
