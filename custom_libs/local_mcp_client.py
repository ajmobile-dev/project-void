"""Streamable HTTP client for local MCP connectors."""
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
            if resp.status == 202 or notify:
                return {}
            body = resp.read().decode("utf-8", errors="replace").strip()
            if body.startswith("data:"):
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
