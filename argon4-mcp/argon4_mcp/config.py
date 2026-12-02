"""Workspace configuration loader for argon4-mcp."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_ALLOWED_COMMANDS: list[str] = [
    "ls",
    "pwd",
    "cat",
    "head",
    "tail",
    "find",
    "grep",
    "rg",
    "wc",
    "du",
    "df",
    "stat",
    "file",
    "uname",
    "whoami",
    "date",
    "uptime",
    "ps",
    "ss",
    "free",
    "git",
    "python",
    "python3",
    "pytest",
    "echo",
    "printf",
    "sort",
    "uniq",
    "cut",
    "awk",
    "sed",
    "jq",
    "env",
    "which",
]


@dataclass(slots=True)
class ChromeWebviewConfig:
    binary_path: str = "auto"
    app_mode: bool = True
    window_width: int = 980
    window_height: int = 740


@dataclass(slots=True)
class WorkspaceConfig:
    active_session: str = "linux-prod-ops"
    os_target: str = "Linux / macOS / WSL"
    working_directory: str = "/python"
    thinking_depth: str = "Medium"
    default_shell: str = "/bin/bash"
    sandbox_mode: str = "block_dangerous"
    allowed_commands: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_COMMANDS))
    timeout_seconds: int = 15
    local_llm_endpoint: str = "http://127.0.0.1:11434/v1/chat/completions"
    local_llm_model: str = "gemma4:latest"
    google_model: str = "gemini-2.5-flash"
    llm_backend: str = "auto"
    custom_libs_dir: str = "/python/custom_libs"
    chrome: ChromeWebviewConfig = field(default_factory=ChromeWebviewConfig)
    pinned_context: list[dict[str, Any]] = field(default_factory=list)


def load_workspace_config(path: str | Path | None = None) -> WorkspaceConfig:
    """Load session_config.json if present, falling back to defaults and env overrides."""
    candidate = Path(path) if path else Path(__file__).resolve().parent.parent / "session_config.json"
    raw: dict[str, Any] = {}
    if candidate.exists():
        raw = json.loads(candidate.read_text(encoding="utf-8"))

    shell = raw.get("shell", {})
    chrome_raw = raw.get("chrome_webview", {})
    llm_raw = raw.get("llm", {})

    raw_allowed = shell.get("allowed_commands")
    allowed_commands = (
        [str(item).strip() for item in raw_allowed if str(item).strip()]
        if isinstance(raw_allowed, list) and raw_allowed
        else list(DEFAULT_ALLOWED_COMMANDS)
    )

    working_dir = os.environ.get(
        "ARGON4_WORKDIR",
        raw.get("working_directory", shell.get("working_directory", "/python")),
    )
    google_model = os.environ.get(
        "ARGON4_GOOGLE_MODEL",
        os.environ.get("GEMINI_MODEL", llm_raw.get("google_model", "gemini-2.5-flash")),
    )
    local_endpoint = os.environ.get(
        "ARGON4_LOCAL_LLM_ENDPOINT",
        raw.get(
            "local_llm_endpoint",
            llm_raw.get("local_endpoint", "http://127.0.0.1:11434/v1/chat/completions"),
        ),
    )
    local_model = os.environ.get(
        "ARGON4_LOCAL_LLM_MODEL",
        llm_raw.get("local_model", "gemma4:latest"),
    )
    llm_backend = os.environ.get(
        "ARGON4_LLM_BACKEND",
        llm_raw.get("backend", "auto"),
    )
    custom_libs_dir = os.environ.get(
        "ARGON4_CUSTOM_LIBS",
        raw.get("custom_libs_dir", "/python/custom_libs"),
    )

    return WorkspaceConfig(
        active_session=str(raw.get("active_session", "linux-prod-ops")),
        os_target=str(raw.get("os_target", "Linux / macOS / WSL")),
        working_directory=str(working_dir),
        thinking_depth=str(raw.get("thinking_depth", "Medium")),
        default_shell=str(shell.get("binary", "/bin/bash")),
        sandbox_mode=str(shell.get("sandbox_mode", "block_dangerous")),
        allowed_commands=allowed_commands,
        timeout_seconds=int(shell.get("timeout_seconds", 15)),
        local_llm_endpoint=str(local_endpoint),
        local_llm_model=str(local_model),
        google_model=str(google_model),
        llm_backend=str(llm_backend),
        custom_libs_dir=str(custom_libs_dir),
        chrome=ChromeWebviewConfig(
            binary_path=str(chrome_raw.get("binary_path", "auto")),
            app_mode=bool(chrome_raw.get("app_mode", True)),
            window_width=int(chrome_raw.get("window_width", 980)),
            window_height=int(chrome_raw.get("window_height", 740)),
        ),
        pinned_context=list(raw.get("pinned_context", [])),
    )
