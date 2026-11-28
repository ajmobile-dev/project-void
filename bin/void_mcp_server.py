#!/usr/bin/env python3
"""Workspace-scoped MCP server for project-void.

Supports both Streamable HTTP (for remote clients like gemini.google.com via HTTPS tunnel)
and stdio (for local CLI clients like Antigravity CLI `agy`).

Environment variables:
    VOID_ROOT          Workspace root directory (default: repo root, parent of bin/)
    VOID_MCP_TRANSPORT Transport mode: "streamable-http" or "stdio" (default: streamable-http)
    VOID_MCP_HOST      Bind address for HTTP mode (default: 127.0.0.1)
    VOID_MCP_PORT      Bind port for HTTP mode (default: 8000)
    VOID_PUBLIC_HOST   Comma-separated public hostnames allowed by DNS-rebinding protection
    VOID_MCP_LOG       Audit log file path (default: ~/.local/state/void-mcp/audit.log)
"""

from __future__ import annotations

import argparse
import logging
import os
import platform
import socket
import subprocess
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent
VOID_ROOT = Path(os.environ.get("VOID_ROOT", str(DEFAULT_REPO_ROOT))).expanduser().resolve()
LOG_PATH = Path(
    os.environ.get("VOID_MCP_LOG", str(Path.home() / ".local" / "state" / "void-mcp" / "audit.log"))
).expanduser()
MAX_OUTPUT = 16_000


def _configure_logging() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
        ],
    )
    return logging.getLogger("void-mcp")


logger = _configure_logging()
mcp = MCPServer("void-workspace", version="0.1.0")


def _safe_path(relative_path: str) -> Path:
    target = (VOID_ROOT / relative_path).resolve()
    if target != VOID_ROOT and VOID_ROOT not in target.parents:
        raise ToolError(f"Access denied: '{relative_path}' resolves outside {VOID_ROOT}")
    return target


def _clip(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    return f"...[truncated {len(text) - limit} chars]...\n{text[-limit:]}"


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_workspace_info() -> dict:
    """Return host runtime details, workspace root path, and current git HEAD commit."""
    git_head = ""
    git_branch = ""
    try:
        git_head = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=VOID_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        git_branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=VOID_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        pass

    return {
        "hostname": socket.gethostname(),
        "system": platform.system(),
        "release": platform.release(),
        "python": platform.python_version(),
        "workspace_root": str(VOID_ROOT),
        "git_branch": git_branch,
        "git_head": git_head,
    }


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_files(subdir: str = ".") -> list[str]:
    """List files and directories inside the project-void workspace."""
    target = _safe_path(subdir)
    if not target.is_dir():
        raise ToolError(f"Not a directory: {subdir}")
    logger.info("list_files path=%s", target)
    return sorted(f"{p.name}/" if p.is_dir() else p.name for p in target.iterdir())


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def read_file(path: str) -> str:
    """Read a UTF-8 text file inside the project-void workspace."""
    target = _safe_path(path)
    if not target.is_file():
        raise ToolError(f"File not found: {path}")
    logger.info("read_file path=%s", target)
    return _clip(target.read_text(encoding="utf-8", errors="replace"))


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        open_world_hint=False,
    )
)
def write_file(path: str, content: str, backup: bool = True) -> str:
    """Write text content to a file inside the workspace, optionally saving a .bak copy first."""
    target = _safe_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if backup and target.exists():
        target.with_name(f"{target.name}.bak").write_bytes(target.read_bytes())
    target.write_text(content, encoding="utf-8")
    logger.info("write_file path=%s bytes=%d backup=%s", target, len(content), backup)
    return f"Wrote {len(content)} bytes to {target.relative_to(VOID_ROOT)}"


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        open_world_hint=True,
    )
)
def run_shell(command: str, subdir: str = ".", timeout: int = 60) -> dict:
    """Run a bash command inside the workspace directory and return exit code, stdout, and stderr."""
    cwd = _safe_path(subdir)
    if not cwd.is_dir():
        raise ToolError(f"Working directory does not exist: {subdir}")
    clamped_timeout = max(1, min(timeout, 300))
    logger.info("run_shell cwd=%s timeout=%ds cmd=%r", cwd, clamped_timeout, command)
    try:
        proc = subprocess.run(
            ["bash", "-lc", command],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=clamped_timeout,
        )
        return {
            "returncode": proc.returncode,
            "stdout": _clip(proc.stdout),
            "stderr": _clip(proc.stderr),
        }
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"Command timed out after {clamped_timeout}s: {exc}") from exc


def _build_allowed_hosts(host: str, port: int, public_hosts_csv: str) -> list[str]:
    hosts = [
        f"127.0.0.1:{port}",
        f"localhost:{port}",
        "127.0.0.1",
        "localhost",
    ]
    if host not in ("127.0.0.1", "localhost", "0.0.0.0"):
        hosts.extend([host, f"{host}:{port}"])
    for raw in public_hosts_csv.split(","):
        entry = raw.strip()
        if entry:
            hosts.append(entry)
            if ":" not in entry:
                hosts.append(f"{entry}:*")
    return list(dict.fromkeys(hosts))


def main() -> None:
    global VOID_ROOT

    parser = argparse.ArgumentParser(description="project-void workspace MCP server")
    parser.add_argument(
        "--transport",
        choices=("streamable-http", "stdio"),
        default=os.environ.get("VOID_MCP_TRANSPORT", "streamable-http"),
        help="MCP transport mode (default: streamable-http)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("VOID_MCP_HOST", "127.0.0.1"),
        help="Bind host for streamable-http (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("VOID_MCP_PORT", "8000")),
        help="Bind port for streamable-http (default: 8000)",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Override workspace root directory",
    )
    parser.add_argument(
        "--public-host",
        default=os.environ.get("VOID_PUBLIC_HOST", ""),
        help="Comma-separated public hostnames for DNS-rebinding allowlist",
    )
    args = parser.parse_args()

    if args.root:
        VOID_ROOT = Path(args.root).expanduser().resolve()
    VOID_ROOT.mkdir(parents=True, exist_ok=True)

    logger.info("Starting void-workspace MCP server transport=%s root=%s", args.transport, VOID_ROOT)

    if args.transport == "stdio":
        mcp.run(transport="stdio")
        return

    allowed_hosts = _build_allowed_hosts(args.host, args.port, args.public_host)
    logger.warning(
        "HTTP mode has no built-in OAuth middleware yet; bind to 127.0.0.1 and add OAuth 2.1 before public exposure."
    )
    mcp.run(
        transport="streamable-http",
        host=args.host,
        port=args.port,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
        ),
    )


if __name__ == "__main__":
    main()
