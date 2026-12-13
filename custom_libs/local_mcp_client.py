"""Streamable HTTP client for local MCP connectors (keeps the server's Mcp-Session-Id once given)."""
import json
import urllib.request
from typing import Any, Optional


class LocalMCPClient:
    """Stateless Streamable-HTTP JSON-RPC client for loopback MCP connectors."""

    def __init__(self, name: str, url: str, headers: Optional[dict[str, str]] = None):
        self.name = name
        self.url = url
        self._req_id = 0
        self.headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **(headers or {}),
        }
        self._initialize()

    def _rpc(
        self,
        method: str,
        params: Optional[dict[str, Any]] = None,
        *,
        notify: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self._req_id += 1
            payload["id"] = self._req_id
        if params is not None:
            payload["params"] = params

        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=self.headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:                 # keep the session: a self-registering hub ties the name to it
                self.headers["Mcp-Session-Id"] = sid
            if resp.status == 202 or notify:
                return {}
            body = resp.read().decode("utf-8", errors="replace").strip()
            if any(ln.startswith("data:") for ln in body.splitlines()):    # SSE (may start with id: or event:)
                lines = [ln[5:].strip() for ln in body.splitlines() if ln.startswith("data:")]
                body = lines[-1] if lines else "{}"
            data = json.loads(body) if body else {}
            if "error" in data:
                raise RuntimeError(f"MCP error from {self.name}.{method}: {data['error']}")
            return data.get("result", {})

    def _initialize(self) -> None:
        res = self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "aiStudio_service", "version": "2.0.0"},
            },
        )
        proto = res.get("protocolVersion")
        if proto:
            self.headers["MCP-Protocol-Version"] = proto
        self._rpc("notifications/initialized", notify=True)

    def list_tools(self) -> list[dict[str, Any]]:
        return self._rpc("tools/list").get("tools", [])

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        result = self._rpc("tools/call", {"name": tool_name, "arguments": arguments})
        blocks = result.get("content")
        if isinstance(blocks, list):
            return "\n".join(
                b.get("text", json.dumps(b, default=str))
                for b in blocks
                if isinstance(b, dict)
            )
        return json.dumps(result, default=str)


# ---- sessions for the self-registering hub (mq-update.md, 12-13) ----------------------------------------------
import threading as _threading
import urllib.error as _urlerror
from pathlib import Path


class McpToolError(RuntimeError):
    """A tool call the server answered with isError: the text is meant for the caller (e.g. "name is taken")."""


def _close(self) -> None:
    """End the session (HTTP DELETE): a self-registering hub frees the name at once."""
    if not self.headers.get("Mcp-Session-Id"):
        return
    try:
        urllib.request.urlopen(urllib.request.Request(self.url, headers=self.headers, method="DELETE"), timeout=5)
    except Exception:   # noqa: BLE001  best effort: the hub frees idle names by itself
        pass
    self.headers.pop("Mcp-Session-Id", None)


def _call_tool_checked(self, tool_name: str, arguments: dict[str, Any]) -> str:
    """call_tool, but an isError answer raises McpToolError with the server's text."""
    result = self._rpc("tools/call", {"name": tool_name, "arguments": arguments})
    text = "\n".join(b.get("text", "") for b in result.get("content", []) if isinstance(b, dict))
    if result.get("isError"):
        raise McpToolError(text or f"{tool_name} failed")
    return text or json.dumps(result.get("structuredContent", result), default=str)


LocalMCPClient.close = _close
LocalMCPClient.call_tool_checked = _call_tool_checked

_shared: dict = {}
_shared_lock = _threading.Lock()


def shared_call(name: str, url: str, headers: dict[str, str], tool: str, arguments: dict[str, Any]) -> str:
    """One long-lived session per (url, headers), so a participant keeps its name between calls. If the hub has
    forgotten the session (released after idle, or restarted), open a new one once and retry. A "taken" or other
    tool error is raised to the caller as McpToolError."""
    who = headers.get("X-MX-Participant")
    key_file = Path.home() / ".config" / "mx-chat" / f"{who}.key" if who else None
    if key_file is not None and key_file.is_file() and "X-MX-Key" not in headers:
        headers = {**headers, "X-MX-Key": key_file.read_text().strip()}      # owner key: share the name (§4.1a)
    key = (url, tuple(sorted(headers.items())))
    for attempt in (1, 2):
        with _shared_lock:
            client = _shared.get(key)
            if client is None:
                client = _shared[key] = LocalMCPClient(name, url, headers)
        try:
            return client.call_tool_checked(tool, arguments)
        except McpToolError as exc:
            if attempt == 1 and "not registered" in str(exc).lower():
                with _shared_lock:
                    _shared.pop(key, None)
                continue
            raise
        except (_urlerror.HTTPError, _urlerror.URLError, OSError, RuntimeError):
            with _shared_lock:
                _shared.pop(key, None)
            if attempt == 2:
                raise
    raise RuntimeError("unreachable")


def close_shared() -> None:
    """End every shared session (call on exit)."""
    with _shared_lock:
        clients = list(_shared.values())
        _shared.clear()
    for client in clients:
        client.close()


import atexit as _atexit
_atexit.register(close_shared)      # free hub names on a clean exit
