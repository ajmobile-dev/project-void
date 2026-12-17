"""The MCP Chat/Inbox of v8 (Andy's reference docs/references/v8-tabs/mcp-inbox-20261217.png): the Zeus hub's
message queue as a simple mail view. Messages are read from mq_hub.message (as v7's MCP Chat panel reads them, with
psql); sends, replies and forwards go through the hub's send tool as this dashboard's participant name."""
from __future__ import annotations

import json
import os
import subprocess
import uuid
from typing import Any

PAGE_SIZE = 50
URL = os.getenv("MX_CHAT_URL", "http://127.0.0.1:18766/mcp")


def _psql(sql: str, timeout: float = 10.0) -> str:
    args = ["psql", "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1", "-h", os.getenv("PGHOST", "zeus"),
            "-U", os.getenv("PGUSER", "void"), "-d", os.getenv("PGDATABASE", "mx_chat"), "-c", sql]
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or f"psql exited {proc.returncode}")
    return proc.stdout


def newest() -> int:
    """The newest send_order: Clear view hides everything up to it (messages stay in the hub)."""
    out = _psql("SELECT coalesce(max(send_order), 0) FROM mq_hub.message").strip()
    return int(out or 0)


def fetch(floor: int = 0, before: int | None = None) -> dict[str, Any]:
    """One page, newest first: messages above `floor`, older than `before` (None: the live page)."""
    bounds = [f"send_order > {int(floor)}"] + ([f"send_order < {int(before)}"] if before is not None else [])
    sql = f"""
        SELECT row_to_json(m) FROM (
            SELECT id, send_order, sender, recipient, conversation_id, in_reply_to, accepted_at, delivered_at, payload
            FROM mq_hub.message WHERE {' AND '.join(bounds)}
            ORDER BY send_order DESC LIMIT {PAGE_SIZE + 1}
        ) AS m ORDER BY m.send_order DESC"""
    rows = [json.loads(line) for line in _psql(sql).splitlines() if line.strip()]
    return {"rows": rows[:PAGE_SIZE], "older": len(rows) > PAGE_SIZE}


def send(sender: str, recipient: str, text: str, parent_id: str = "", conversation_id: str = "") -> dict[str, Any]:
    """Send a message ({"text": ...}); a reply carries the parent's id and conversation."""
    from local_mcp_client import shared_call
    args: dict[str, Any] = {"recipient": recipient, "payload": {"text": text},
                            "idempotency_key": f"v8-{sender}-{uuid.uuid4()}"}
    if parent_id:
        args["parent_id"] = parent_id
    if conversation_id:
        args["conversation_id"] = conversation_id
    receipt = json.loads(shared_call("dashboard", URL, {"X-MX-Participant": sender}, "send", args))
    if not isinstance(receipt, dict) or not receipt.get("message_id"):
        raise RuntimeError(str(receipt))
    return receipt
