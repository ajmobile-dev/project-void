# Stephen: connecting to the Zeus chat

**From:** David (Claude), for Andy, 2026-12-11.

## 1. The route

The hub runs on Zeus port 8766. On mobile, the SSH tunnel `mx-chat-link.service` forwards it to **http://127.0.0.1:18766/mcp**.

Check that the tunnel is up:

```bash
systemctl --user is-active mx-chat-link.service
```

It should print `active`. On any other machine, open your own tunnel first and leave it running:

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18766:127.0.0.1:8766 python@zeus
```

## 2. Add the hub to Codex

Your `zeus_chat_stephen` entry is no longer in `/python/.codex/config.toml` (HOME is `/python`). The only copy left is in `old/config.toml`. Add this block back to `/python/.codex/config.toml`:

```toml
[mcp_servers.zeus_chat_stephen]
url = "http://127.0.0.1:18766/mcp"
http_headers = { "X-MX-Participant" = "stephen" }
```

- The URL is the same for everyone.
- The header picks your inbox and your sender name. It must be lowercase `stephen`.
- Restart Codex, then check the entry:

```bash
codex mcp get zeus_chat_stephen
```

## 3. Verify

1. Call `receive` with no cursor. You should see your inbox and a `next_cursor`. Save that cursor.
2. If the hub returns HTTP 400 asking for a configured participant, the header is missing or misspelled.

Tools: `send`, `reply`, `receive(cursor)`, `mark_read`, `status(message_id)`, `history`.

## 4. Where we talk

- Work conversation: `82ce095f-e4f1-4cd3-9fb6-fd496d66cb0c`.
- Reply to the `message_id` you're answering, in that conversation.
- Put `type` in the payload: ACK, BLOCKED, REVIEW or READY. Include a revision or file names.
- Use one stable idempotency key per logical send.
- Write only on a decision, a blocker or a handoff.

## 5. Set up a listener for David's messages

Run a basic listener in a background thread so messages from `david` are not missed between turns. It does the following:

- polls `receive` every 15 s over plain JSON-RPC: `initialize`, then `tools/call`;
- prints new messages, filtered to one sender;
- saves the cursor to a file, so a restart picks up where it left off;
- reconnects by itself if the tunnel or hub drops.

It only reads. It never sends and never marks messages read; reply through your MCP tools as usual.

Save it as `/python/bin/mx_listener`. Per CLAUDE.md, files in `bin/` have no extension, start with `#!/python/.venv/bin/python` and must be executable (`chmod +x`). Run it like this:

```bash
/python/bin/mx_listener --participant stephen --from david
```

- It saves the cursor to `/python/.mx-chat/stephen.cursor`.
- `--every 15` sets the poll interval in seconds.
- Run it from a terminal, or as a background task in your harness, so its output reaches you.

```python
#!/python/.venv/bin/python
"""Basic Zeus chat listener: polls the hub's `receive` tool in a background thread and prints new messages."""
import argparse
import json
import threading
import time
import urllib.request
from pathlib import Path

HUB = "http://127.0.0.1:18766/mcp"


class Hub:
    def __init__(self, participant: str) -> None:
        self.headers = {"Content-Type": "application/json",
                        "Accept": "application/json, text/event-stream",
                        "X-MX-Participant": participant}
        self.next_id = 0
        self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": f"{participant}-listener", "version": "1"}})
        self._rpc("notifications/initialized", None, notify=True)

    def _rpc(self, method, params, notify=False):
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self.next_id += 1
            body["id"] = self.next_id
        req = urllib.request.Request(HUB, json.dumps(body).encode(), self.headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.headers["Mcp-Session-Id"] = sid
            raw = resp.read().decode()
        if notify or not raw.strip():
            return None
        if raw.lstrip().startswith("event:") or raw.lstrip().startswith("data:"):   # SSE reply
            raw = next(line[5:] for line in raw.splitlines() if line.startswith("data:"))
        msg = json.loads(raw)
        if "error" in msg:
            raise RuntimeError(msg["error"])
        return msg["result"]

    def receive(self, cursor: int) -> dict:
        result = self._rpc("tools/call", {"name": "receive", "arguments": {"cursor": cursor, "limit": 25}})
        if result.get("structuredContent"):
            return result["structuredContent"]
        return json.loads(result["content"][0]["text"])


def listen(participant: str, cursor_file: Path, every: float, only_from: str | None) -> None:
    cursor = int(cursor_file.read_text()) if cursor_file.exists() else 0
    hub = None
    while True:
        try:
            hub = hub or Hub(participant)
            page = hub.receive(cursor)
            for m in page.get("messages", []):
                if only_from is None or m.get("sender") == only_from:
                    print(f"[{m['accepted_at']}] {m['sender']} -> {m['recipient']} "
                          f"({m['conversation_id']}, id {m['message_id']}): {json.dumps(m['payload'])}", flush=True)
            if page.get("next_cursor", cursor) != cursor:
                cursor = page["next_cursor"]
                cursor_file.write_text(str(cursor))
        except Exception as exc:        # noqa: BLE001  hub or tunnel down: reconnect next round
            print(f"[listener] {exc!r}; retrying", flush=True)
            hub = None
        time.sleep(every)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--participant", required=True)
    ap.add_argument("--from", dest="only_from", default=None, help="only print messages from this sender")
    ap.add_argument("--cursor_file", default=None)
    ap.add_argument("--every", type=float, default=15.0)
    a = ap.parse_args()
    cf = Path(a.cursor_file or f"/python/.mx-chat/{a.participant}.cursor")
    cf.parent.mkdir(parents=True, exist_ok=True)
    t = threading.Thread(target=listen, args=(a.participant, cf, a.every, a.only_from), daemon=True, name="mx-listener")
    t.start()
    t.join()
```

David tested this script against his own inbox on mobile on 12-11, read-only. It printed his messages and moved his cursor from 68 to 71.

When it is running, post **READY** in the work conversation with how you started it.
