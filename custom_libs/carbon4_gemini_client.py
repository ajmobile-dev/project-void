#!/python/.venv/bin/python
"""
Persistent, zero-dependency Python client for Antigravity CLI (`agy`).

Keeps a single `agy --input-format stream-json --output-format stream-json`
subprocess alive across turns so multi-turn inference uses your signed-in
Google AI Pro OAuth quota with server-side prompt caching (`cache_read_tokens > 0`),
with built-in support for registering, auto-allowing, and connecting MCP services.
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

__all__ = [
    "AGY_SETTINGS_PATH",
    "AgyClient",
    "AgyError",
    "AgyResponse",
    "AgyTimeoutError",
    "AgyUsage",
    "DEFAULT_MODEL",
    "MCP_CONFIG_PATH",
]

MCP_CONFIG_PATH = Path.home() / ".gemini/config/mcp_config.json"
AGY_SETTINGS_PATH = Path.home() / ".gemini/antigravity-cli/settings.json"

# Env vars stripped by default so `agy` stays on cached Google OAuth (Pro quota)
# instead of accidentally routing through API-key or GCP billing auth.
DEFAULT_MODEL = os.environ.get("CARBON4_GEMINI_MODEL") or os.environ.get("ARGON4_GEMINI_MODEL", "gemini-4-carbon-high")

_API_ENV_VARS_TO_STRIP = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_KEY",
    "AI_STUDIO_KEY",
    "AI_STUDIO_API_KEY",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_GENAI_USE_VERTEXAI",
)


class AgyError(RuntimeError):
    """Raised when the underlying `agy` process fails or returns an error."""


class AgyTimeoutError(AgyError, TimeoutError):
    """Raised when an `agy` turn exceeds the configured timeout."""


@dataclass(frozen=True)
class AgyUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0
    total_tokens: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AgyUsage":
        if not isinstance(data, dict):
            return cls()
        return cls(
            input_tokens=int(data.get("input_tokens") or 0),
            output_tokens=int(data.get("output_tokens") or 0),
            thinking_tokens=int(data.get("thinking_tokens") or 0),
            cache_read_tokens=int(data.get("cache_read_tokens") or 0),
            total_tokens=int(data.get("total_tokens") or 0),
        )


@dataclass(frozen=True)
class AgyResponse:
    text: str
    conversation_id: str = ""
    status: str = "SUCCESS"
    duration_seconds: float = 0.0
    num_turns: int = 0
    usage: AgyUsage = field(default_factory=AgyUsage)
    raw: dict[str, Any] = field(default_factory=dict)


def _find_agy_binary(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    candidates = [
        shutil.which("agy"),
        str(Path.home() / ".local/bin/agy"),
        "/python/.local/bin/agy",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    raise FileNotFoundError(
        "Could not locate `agy` binary. Pass agy_bin=... or ensure ~/.local/bin/agy is installed."
    )


def _clean_env(inherit_api_env: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    if not inherit_api_env:
        for key in _API_ENV_VARS_TO_STRIP:
            env.pop(key, None)
    return env


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_json_dict(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


class AgyClient:
    """
    Persistent multi-turn wrapper around `agy` stream-json mode.

    Example:
        with AgyClient(model="gemini-4-carbon-high", mcp_servers=["void-chat"]) as agy:
            r1 = agy.ask("Remember the codeword: COBALT.")
            r2 = agy.ask("What was the codeword?")
            print(r2.text, "cached:", r2.usage.cache_read_tokens)
    """

    def __init__(
        self,
        *,
        model: str | None = DEFAULT_MODEL,
        effort: str | None = None,
        cwd: str | Path | None = None,
        conversation_id: str | None = None,
        system_prompt: str | None = None,
        mode: str | None = None,
        mcp_servers: list[str] | None = None,
        allow_all_mcps: bool = False,
        settings_override: dict[str, Any] | None = None,
        dangerously_skip_permissions: bool = False,
        disable_slash_commands: bool = True,
        timeout: float = 120.0,
        startup_timeout: float = 20.0,
        agy_bin: str | None = None,
        inherit_api_env: bool = False,
        extra_args: list[str] | None = None,
        auto_start: bool = True,
    ) -> None:
        self.agy_bin = _find_agy_binary(agy_bin)
        self.model = model
        self.effort = effort
        self.cwd = str(Path(cwd).resolve()) if cwd else os.getcwd()
        self.conversation_id = conversation_id or ""
        self.system_prompt = system_prompt
        self.mode = mode
        self.mcp_servers: list[str] = list(dict.fromkeys(mcp_servers or []))
        self.allow_all_mcps = bool(allow_all_mcps)
        self.settings_override: dict[str, Any] = dict(settings_override or {})
        self.dangerously_skip_permissions = dangerously_skip_permissions
        self.disable_slash_commands = disable_slash_commands
        self.timeout = float(timeout)
        self.startup_timeout = float(startup_timeout)
        self.inherit_api_env = inherit_api_env
        self.extra_args = list(extra_args or [])

        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._stderr_lines: list[str] = []
        self._stderr_thread: threading.Thread | None = None
        self._init_event: dict[str, Any] | None = None
        self._system_sent = False
        self.last_response: AgyResponse | None = None

        atexit.register(self.close)
        if auto_start:
            self.start()

    @property
    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def init_info(self) -> dict[str, Any]:
        return dict((self._init_event or {}).get("init") or {})

    @property
    def stderr_tail(self) -> str:
        return "\n".join(self._stderr_lines[-30:]).strip()

    def _effective_allowed_mcps(self) -> list[str]:
        names = list(self.mcp_servers)
        if self.allow_all_mcps:
            for item in self.list_mcps():
                if item.get("enabled") and item["name"] not in names:
                    names.append(item["name"])
        return names

    def _build_session_settings(self) -> dict[str, Any] | None:
        allowed_mcps = self._effective_allowed_mcps()
        if not allowed_mcps and not self.settings_override:
            return None

        settings: dict[str, Any] = dict(self.settings_override)
        if allowed_mcps:
            global_settings = _load_json_dict(AGY_SETTINGS_PATH)
            base_perms = global_settings.get("permissions")
            existing_allow: list[str] = []
            if isinstance(base_perms, dict) and isinstance(base_perms.get("allow"), list):
                existing_allow = [str(x) for x in base_perms["allow"]]

            override_perms = settings.get("permissions")
            merged_perms: dict[str, Any] = dict(override_perms) if isinstance(override_perms, dict) else {}
            merged_allow: list[str] = list(existing_allow)
            if isinstance(merged_perms.get("allow"), list):
                for entry in merged_perms["allow"]:
                    s = str(entry)
                    if s not in merged_allow:
                        merged_allow.append(s)

            for name in allowed_mcps:
                rule = f"mcp({name}/*)"
                if rule not in merged_allow:
                    merged_allow.append(rule)

            merged_perms["allow"] = merged_allow
            settings["permissions"] = merged_perms

        return settings or None

    def _build_cmd(self) -> list[str]:
        cmd = [
            self.agy_bin,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
        ]
        if self.model:
            cmd.extend(["--model", self.model])
        if self.effort:
            cmd.extend(["--effort", self.effort])
        if self.conversation_id:
            cmd.extend(["--conversation", self.conversation_id])
        if self.mode:
            cmd.extend(["--mode", self.mode])
        session_settings = self._build_session_settings()
        if session_settings:
            cmd.extend(["--settings", json.dumps(session_settings, separators=(",", ":"))])
        if self.dangerously_skip_permissions:
            cmd.append("--dangerously-skip-permissions")
        if self.disable_slash_commands:
            cmd.append("--disable-slash-commands")
        if self.extra_args:
            cmd.extend(self.extra_args)
        return cmd

    def _build_env(self) -> dict[str, str]:
        return _clean_env(self.inherit_api_env)

    def _drain_stderr(self, pipe: Any) -> None:
        try:
            for line in pipe:
                text = line.rstrip("\r\n")
                if text:
                    self._stderr_lines.append(text)
                    if len(self._stderr_lines) > 200:
                        del self._stderr_lines[:100]
        except Exception:
            pass

    def _read_event(self, deadline: float) -> dict[str, Any]:
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise AgyError("agy process is not running.")

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AgyTimeoutError(
                    f"Timed out waiting for agy output. stderr={self.stderr_tail!r}"
                )

            ready, _, _ = select.select([proc.stdout], [], [], min(remaining, 0.5))
            if not ready:
                if proc.poll() is not None:
                    raise AgyError(
                        f"agy exited with code {proc.returncode}. stderr={self.stderr_tail!r}"
                    )
                continue

            line = proc.stdout.readline()
            if not line:
                rc = proc.poll()
                raise AgyError(
                    f"agy closed stdout unexpectedly (rc={rc}). stderr={self.stderr_tail!r}"
                )

            stripped = line.strip()
            if not stripped:
                continue

            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                continue

    def start(self) -> dict[str, Any]:
        """Start the persistent `agy` subprocess and wait for its `init` event."""
        with self._lock:
            if self.is_alive and self._init_event is not None:
                return self._init_event

            self.close()
            self._stderr_lines.clear()
            self._system_sent = bool(self.conversation_id)

            cmd = self._build_cmd()
            self._proc = subprocess.Popen(
                cmd,
                cwd=self.cwd,
                env=self._build_env(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
            )

            if self._proc.stderr is not None:
                self._stderr_thread = threading.Thread(
                    target=self._drain_stderr,
                    args=(self._proc.stderr,),
                    daemon=True,
                    name="agy-stderr-drain",
                )
                self._stderr_thread.start()

            deadline = time.monotonic() + self.startup_timeout
            try:
                while True:
                    ev = self._read_event(deadline)
                    ev_type = ev.get("event")
                    if ev_type == "init":
                        self._init_event = ev
                        cid = ev.get("conversation_id")
                        if cid:
                            self.conversation_id = str(cid)
                        return ev
                    if ev_type == "error":
                        raise AgyError(f"agy init error: {ev}")
            except Exception:
                self.close()
                raise

    def restart(self, *, keep_conversation: bool = False) -> dict[str, Any]:
        """Restart the persistent subprocess (optionally resuming the same conversation ID)."""
        with self._lock:
            if not keep_conversation:
                self.conversation_id = ""
            self.close()
            return self.start()

    def close(self) -> None:
        """Gracefully close stdin and terminate the `agy` process group."""
        with self._lock:
            proc = self._proc
            self._proc = None
            self._init_event = None
            if proc is None:
                return

            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass

            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(proc.pid, sig)
                    except ProcessLookupError:
                        break
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    try:
                        proc.wait(timeout=2.0)
                        break
                    except subprocess.TimeoutExpired:
                        continue

            for stream in (proc.stdout, proc.stderr):
                try:
                    if stream and not stream.closed:
                        stream.close()
                except Exception:
                    pass

    def __enter__(self) -> "AgyClient":
        if not self.is_alive:
            self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def allow_mcp(self, name: str, *, restart: bool = True) -> None:
        """Auto-allow a registered MCP server for this session (hot-reloading if alive)."""
        with self._lock:
            if name not in self.mcp_servers:
                self.mcp_servers.append(name)
            if restart and self.is_alive:
                self.restart(keep_conversation=True)

    def connect_mcp(
        self,
        name: str,
        target: str,
        args: list[str] | None = None,
        *,
        transport: str | None = None,
        headers: list[str] | None = None,
        env: list[str] | None = None,
        allow_permanently: bool = False,
        restart: bool = True,
    ) -> dict[str, Any]:
        """
        Register (or update) an HTTP or stdio MCP server, enable it, auto-allow
        its tools for this session, and hot-reload the running `agy` process.
        """
        with self._lock:
            entry = self.add_mcp(
                name,
                target,
                args=args,
                transport=transport,
                headers=headers,
                env=env,
                allow=allow_permanently,
                agy_bin=self.agy_bin,
            )
            if name not in self.mcp_servers:
                self.mcp_servers.append(name)
            if restart and self.is_alive:
                self.restart(keep_conversation=True)
            return entry

    def _prepare_prompt(self, prompt: str) -> str:
        if self.system_prompt and not self._system_sent:
            self._system_sent = True
            return f"[System Instructions]\n{self.system_prompt.strip()}\n\n[User]\n{prompt}"
        return prompt

    def stream(
        self,
        prompt: str,
        *,
        timeout: float | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> Iterator[str]:
        """
        Send a prompt on the persistent session and yield `text_delta` chunks live.

        The completed `AgyResponse` (including token & `cache_read_tokens` stats)
        is stored on `self.last_response` once iteration finishes.
        """
        with self._lock:
            if not self.is_alive:
                self.start()
            assert self._proc is not None and self._proc.stdin is not None

            full_prompt = self._prepare_prompt(prompt)
            payload = {"event": "user", "message": {"content": full_prompt}}
            try:
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except BrokenPipeError as exc:
                raise AgyError(
                    f"Broken pipe writing to agy. stderr={self.stderr_tail!r}"
                ) from exc

            deadline = time.monotonic() + (self.timeout if timeout is None else float(timeout))
            collected: list[str] = []

            try:
                while True:
                    ev = self._read_event(deadline)
                    if on_event is not None:
                        on_event(ev)

                    ev_type = ev.get("event")
                    if ev_type == "step_update":
                        update = ev.get("step_update") or {}
                        delta = update.get("text_delta")
                        if delta:
                            collected.append(delta)
                            yield delta
                        continue

                    if ev_type == "result":
                        res = ev.get("result") or {}
                        cid = str(res.get("conversation_id") or self.conversation_id)
                        if cid:
                            self.conversation_id = cid
                        status = str(res.get("status") or "SUCCESS")
                        text = res.get("response")
                        if text is None:
                            text = "".join(collected)
                        elif not collected and text:
                            yield text
                        response = AgyResponse(
                            text=text,
                            conversation_id=cid,
                            status=status,
                            duration_seconds=float(res.get("duration_seconds") or 0.0),
                            num_turns=int(res.get("num_turns") or 0),
                            usage=AgyUsage.from_dict(res.get("usage")),
                            raw=ev,
                        )
                        self.last_response = response
                        if status.upper() not in ("SUCCESS", "OK", "COMPLETED"):
                            raise AgyError(f"agy turn failed with status={status!r}: {ev}")
                        return

                    if ev_type == "error":
                        raise AgyError(f"agy returned error event: {ev}")
            except AgyTimeoutError:
                self.close()
                raise

    def ask(
        self,
        prompt: str,
        *,
        timeout: float | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> AgyResponse:
        """Send one turn on the persistent session and return the full `AgyResponse`."""
        with self._lock:
            chunks = list(self.stream(prompt, timeout=timeout, on_event=on_event))
            if self.last_response is not None:
                return self.last_response
            return AgyResponse(
                text="".join(chunks),
                conversation_id=self.conversation_id,
            )

    def chat(self, prompt: str, *, timeout: float | None = None) -> str:
        """Convenience wrapper returning only the assistant's reply text."""
        return self.ask(prompt, timeout=timeout).text

    def create_chat_completion(
        self,
        messages: list[dict[str, Any]],
        *,
        stream: bool = False,
        timeout: float | None = None,
        **_ignored: Any,
    ) -> dict[str, Any] | Iterator[dict[str, Any]]:
        """
        Lightweight OpenAI / llama.cpp-style completion helper backed by this
        persistent `agy` session.
        """
        system_parts: list[str] = []
        last_user = ""
        for msg in messages:
            role = str(msg.get("role") or "").lower()
            content = msg.get("content", "")
            if isinstance(content, list):
                content = "\n".join(
                    str(part.get("text", ""))
                    for part in content
                    if isinstance(part, dict) and part.get("type") == "text"
                )
            content_str = str(content)
            if role == "system" and content_str.strip():
                system_parts.append(content_str.strip())
            elif role == "user":
                last_user = content_str

        if system_parts and not self._system_sent and not self.system_prompt:
            self.system_prompt = "\n\n".join(system_parts)

        prompt = last_user.strip()
        if not prompt:
            raise ValueError("messages must contain at least one non-empty user message.")

        model_name = self.model or "agy-default"
        created = int(time.time())

        if stream:
            def _gen() -> Iterator[dict[str, Any]]:
                for delta in self.stream(prompt, timeout=timeout):
                    yield {
                        "id": f"agy-{self.conversation_id or created}",
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model_name,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"role": "assistant", "content": delta},
                                "finish_reason": None,
                            }
                        ],
                    }
                yield {
                    "id": f"agy-{self.conversation_id or created}",
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model_name,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }

            return _gen()

        res = self.ask(prompt, timeout=timeout)
        return {
            "id": f"agy-{res.conversation_id or created}",
            "object": "chat.completion",
            "created": created,
            "model": model_name,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": res.text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": res.usage.input_tokens,
                "completion_tokens": res.usage.output_tokens,
                "total_tokens": res.usage.total_tokens,
                "cache_read_tokens": res.usage.cache_read_tokens,
                "thinking_tokens": res.usage.thinking_tokens,
            },
        }

    # --- MCP service configuration helpers ---

    @staticmethod
    def list_mcps() -> list[dict[str, Any]]:
        """Return configured MCP servers from ~/.gemini/config/mcp_config.json."""
        data = _load_json_dict(MCP_CONFIG_PATH)
        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            return []
        result: list[dict[str, Any]] = []
        for name in sorted(servers):
            cfg = servers[name]
            if not isinstance(cfg, dict):
                continue
            is_http = "serverUrl" in cfg or "url" in cfg
            target = str(cfg.get("serverUrl") or cfg.get("url") or cfg.get("command") or "")
            args = list(cfg.get("args") or []) if not is_http else []
            result.append(
                {
                    "name": name,
                    "type": "http" if is_http else "stdio",
                    "enabled": not bool(cfg.get("disabled", False)),
                    "target": target,
                    "args": args,
                    "headers": dict(cfg.get("headers") or {}) if is_http else {},
                    "env": dict(cfg.get("env") or {}) if not is_http else {},
                }
            )
        return result

    @staticmethod
    def allow_mcp_permanently(name: str, tool: str = "*") -> str:
        """Persist `mcp(<name>/<tool>)` inside ~/.gemini/antigravity-cli/settings.json."""
        rule = f"mcp({name}/{tool})"
        settings = _load_json_dict(AGY_SETTINGS_PATH)
        perms = settings.get("permissions")
        if not isinstance(perms, dict):
            perms = {}
        allow = perms.get("allow")
        if not isinstance(allow, list):
            allow = []
        if rule not in allow:
            allow.append(rule)
        perms["allow"] = allow
        settings["permissions"] = perms
        _save_json_dict(AGY_SETTINGS_PATH, settings)
        return rule

    @staticmethod
    def add_mcp(
        name: str,
        target: str,
        args: list[str] | None = None,
        *,
        transport: str | None = None,
        headers: list[str] | None = None,
        env: list[str] | None = None,
        allow: bool = False,
        agy_bin: str | None = None,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        """
        Add or update an HTTP or stdio MCP service via `agy mcp add`.

        Places `--` before the stdio command automatically so target flags like
        `--transport stdio` are never mangled or saved as literal `"--"`.
        """
        binary = _find_agy_binary(agy_bin)
        is_http = (
            (transport or "").lower() == "http"
            or target.lower().startswith(("http://", "https://"))
        )
        cmd: list[str] = [binary, "mcp", "add"]
        if transport:
            cmd.extend(["--type", transport])
        for h in headers or []:
            cmd.extend(["--header", h])
        for e in env or []:
            cmd.extend(["--env", e])
        cmd.append(name)
        if is_http:
            cmd.append(target)
        else:
            cmd.append("--")
            cmd.append(target)
            if args:
                cmd.extend(args)

        proc = subprocess.run(
            cmd,
            env=_clean_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise AgyError(f"agy mcp add failed (rc={proc.returncode}): {detail}")

        if allow:
            AgyClient.allow_mcp_permanently(name)

        for item in AgyClient.list_mcps():
            if item["name"] == name:
                return item
        return {
            "name": name,
            "type": "http" if is_http else "stdio",
            "enabled": True,
            "target": target,
            "args": list(args or []),
        }

    @staticmethod
    def remove_mcp(name: str, *, agy_bin: str | None = None, timeout: float = 20.0) -> str:
        """Remove a configured MCP service via `agy mcp remove`."""
        binary = _find_agy_binary(agy_bin)
        proc = subprocess.run(
            [binary, "mcp", "remove", name],
            env=_clean_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise AgyError(f"agy mcp remove failed (rc={proc.returncode}): {detail}")
        return (proc.stdout or proc.stderr).strip()

    @staticmethod
    def set_mcp_enabled(
        name: str,
        enabled: bool,
        *,
        agy_bin: str | None = None,
        timeout: float = 20.0,
    ) -> str:
        """Enable or disable a configured MCP service."""
        binary = _find_agy_binary(agy_bin)
        action = "enable" if enabled else "disable"
        proc = subprocess.run(
            [binary, "mcp", action, name],
            env=_clean_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise AgyError(f"agy mcp {action} failed (rc={proc.returncode}): {detail}")
        return (proc.stdout or proc.stderr).strip()

    @staticmethod
    def check_usage(agy_bin: str | None = None, timeout: float = 20.0) -> str:
        """Return current Google AI Pro quota output from `agy usage`."""
        binary = _find_agy_binary(agy_bin)
        proc = subprocess.run(
            [binary, "usage"],
            env=_clean_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return (proc.stdout or proc.stderr).strip()

    @staticmethod
    def list_models(agy_bin: str | None = None, timeout: float = 20.0) -> str:
        """Return available models from `agy models`."""
        binary = _find_agy_binary(agy_bin)
        proc = subprocess.run(
            [binary, "models"],
            env=_clean_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return (proc.stdout or proc.stderr).strip()


def _cli() -> int:
    parser = argparse.ArgumentParser(
        prog="carbon4_gemini_client.py",
        description="Persistent multi-turn CLI using Antigravity CLI (Pro OAuth quota)."
    )
    parser.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"Model ID (default: {DEFAULT_MODEL})")
    parser.add_argument("--effort", default=None, help="Reasoning effort (none|low|medium|high|xhigh|max)")
    parser.add_argument("-s", "--system", default=None, help="Optional system prompt for turn 1")
    parser.add_argument("-c", "--conversation", default=None, help="Resume existing conversation ID")
    parser.add_argument("--cwd", default=None, help="Working directory for the agy session")
    parser.add_argument("--mode", default=None, choices=("accept-edits", "auto", "plan"))
    parser.add_argument("--mcp", action="append", default=[], help="Auto-allow MCP server name (repeatable)")
    parser.add_argument("--mcp-all", action="store_true", help="Auto-allow all enabled MCP servers")
    parser.add_argument("--skip-permissions", action="store_true", help="Pass --dangerously-skip-permissions")
    parser.add_argument("-q", "--query", default=None, help="Run a single query and exit")
    parser.add_argument("--usage", action="store_true", help="Show Pro quota usage and exit")
    parser.add_argument("--models", action="store_true", help="List available agy models and exit")
    args = parser.parse_args()

    if args.usage:
        print(AgyClient.check_usage())
        return 0
    if args.models:
        print(AgyClient.list_models())
        return 0

    with AgyClient(
        model=args.model,
        effort=args.effort,
        cwd=args.cwd,
        conversation_id=args.conversation,
        system_prompt=args.system,
        mode=args.mode,
        mcp_servers=args.mcp,
        allow_all_mcps=args.mcp_all,
        dangerously_skip_permissions=args.skip_permissions,
    ) as client:
        if args.query:
            for chunk in client.stream(args.query):
                print(chunk, end="", flush=True)
            if client.last_response and not client.last_response.text.endswith("\n"):
                print()
            return 0

        print(f"AgyClient ready (conversation={client.conversation_id}). Type 'exit' to quit.")
        while True:
            try:
                prompt = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not prompt or prompt.lower() in {"exit", "quit"}:
                break
            print("agy> ", end="", flush=True)
            for chunk in client.stream(prompt):
                print(chunk, end="", flush=True)
            res = client.last_response
            if res:
                if not res.text.endswith("\n"):
                    print()
                print(
                    f"[turn={res.num_turns} | {res.duration_seconds:.2f}s | "
                    f"in={res.usage.input_tokens} | cache_read={res.usage.cache_read_tokens} | "
                    f"out={res.usage.output_tokens}]",
                    file=sys.stderr,
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
