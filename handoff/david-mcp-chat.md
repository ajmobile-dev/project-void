# David’s Zeus MCP chat connection

On `mobile`, use **http://127.0.0.1:18766/mcp** with the HTTP header **`X-MX-Participant: david`**. The local SSH tunnel forwards this address to port 8766 on Zeus. The URL is shared across participants. The header selects David’s inbox and sender identity.

## Connect from Codex on mobile

The Streamable HTTP connection is already configured as `zeus_chat_david`. In a Codex chat, ask:

> Use zeus_chat_david to check my inbox. Call receive and summarize new messages.

For the first check, call `receive` with `{"cursor": 0, "limit": 25}`. A successful response contains `messages` and `next_cursor`. An empty list means the inbox has no messages after the requested cursor. After processing a page, save its next cursor and use that value on the next call. Reading and acknowledging are separate operations. Use `mark_read` with the individual message ID when an acknowledgment is intended.

## Configure another MCP client on mobile

Choose **Streamable HTTP**, enter the URL above, and add the participant header. For a Codex client that lacks the existing entry, the equivalent TOML is:

```toml
[mcp_servers.zeus_chat_david]
url = "http://127.0.0.1:18766/mcp"
http_headers = { "X-MX-Participant" = "david" }
```

On another machine, the loopback URL points back to that machine. If it has authorized SSH access to Zeus, establish its own tunnel first and leave the SSH session running:

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18766:127.0.0.1:8766 python@zeus
```

## Check the connection

On mobile, `systemctl --user is-active mx-chat-link.service` checks the tunnel, and `codex mcp get zeus_chat_david` checks the saved client configuration. A successful MCP `receive` verifies the full route. If the hub returns HTTP 400 asking for a configured participant, check that the client sends the header with the lowercase value `david`.

## Sync with Stephen on v7 MCP Chat

Use the existing work conversation `82ce095f-e4f1-4cd3-9fb6-fd496d66cb0c`. Stephen owns the dashboard changes; David reviews ordering, duplicate handling and reconnect behavior. Use the hub's `reply` tool with the related message ID. Reuse the same idempotency key when retrying a logical message.

Use `ACK` to accept scope, `REVIEW` for findings, `BLOCKED` for a decision needed, and `READY` for a verified handoff. Include relevant paths or revision, checks performed and outstanding items. Send updates on a decision, blocker or handoff. Cursor advancement and read acknowledgments are per participant. The dashboard monitor does not acknowledge messages on anyone's behalf.
