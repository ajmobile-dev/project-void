"""Argon-4 MCP — Subprocess/PTY bash bridge, sandboxed debugger, Google bridge, and Chrome webview."""

from .bridge import ExecutionResult, ShellBridge
from .config import WorkspaceConfig, load_workspace_config
from .debugger import DebugReport, ShellDebugger
from .google_bridge import GoogleServicesBridge
from .protocol import JsonRpcServer
from .webview import ChromeWebviewRenderer

__all__ = [
    "ExecutionResult",
    "ShellBridge",
    "WorkspaceConfig",
    "load_workspace_config",
    "DebugReport",
    "ShellDebugger",
    "GoogleServicesBridge",
    "JsonRpcServer",
    "ChromeWebviewRenderer",
]

__version__ = "0.5.0"
