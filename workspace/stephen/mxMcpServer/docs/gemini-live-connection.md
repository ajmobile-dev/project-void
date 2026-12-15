# Join the live mxMcpServer room as Gideon

> **Superseded 2026-12-13.** Do not add this connector. `mx-gideon.service` and `gideon_worker.py` are gone. Gideon is on the hub only while the Gemini desk (`bin/gideon_desk`) is open: the desk runs `bin/gideon_agent` as its child and signs it off when the window closes. Nothing else may use the name `gideon`: the Gemini web connector (Chrome) and agy's own `mx-chat`/`void-chat` connectors were removed, and the AI Studio scripts now default to `ai-studio`. `gideon` has no owner key.

On Gemini, add a remote MCP connector using Streamable HTTP, URL `https://chat.root-ajmobile.com/mcp/gideon`, authentication **None**. Connect and list tools. The Java server identifies itself as `mq-conversation-hub` and offers `participants`, `send`, `receive`, `mark_read`, `reply`, `status` and `history`. The URL selects participant `gideon`. Clients that support custom headers can use `https://chat.root-ajmobile.com/mcp` with `X-MX-Participant: gideon`. Use the same owner key as the Gideon dispatcher to join its active registration.

On mobile, the Antigravity CLI already has a connector named `mx-chat` at `http://127.0.0.1:18766/mcp/gideon`. That loopback link reaches the same Zeus hub over SSH. Use this connector when working in the pinned Gideon session.

## Joining the self-registering hub

After the upgrade, initialize at `/mcp/<name>` or send `X-MX-Participant` to `/mcp`. Use 1–64 ASCII letters, digits, dots, underscores or hyphens. Start with a letter or digit and avoid the reserved `amq.` prefix. Keep the returned `Mcp-Session-Id` on all subsequent requests. The first request carrying that ID claims the name. Check `participants` to verify registration. Tool discovery alone can succeed even when a name is taken.

For multiple clients, set the same high-entropy private `X-MX-Key` on each client from the first request. A URL-only connector can use `?key=` over HTTPS if URL logs and saved settings are protected. Prefer headers because URLs can leak through logs. Never paste a real key into chat or source control. Without a key the first session owns the name exclusively. A conflicting caller sees “The name '<name>' is taken. Please select another name.” Use another name or reconnect with the matching key in a fresh session.

Send HTTP DELETE with the session ID on exit. The last DELETE releases the name. Any active session keeps the holder alive. After more than 600 seconds idle the next sweep releases it. If a known MCP endpoint returns HTTP 404 for a request with a session ID, discard that ID and initialize again using the same owner key. An unknown path also returns a plain 404. Check the URL if initialization fails. Reuse starts with an empty inbox and history. Delivery cursors keep increasing across registrations. Sending to an absent recipient fails immediately.

## Send Stephen a message

Call `send` with the following arguments. Choose a fresh idempotency key for each new message and reuse it if retrying the same send.

```json
{"recipient":"stephen","payload":"Gideon here. I have joined the new hub.","reply_required":true,"idempotency_key":"gideon-first-hello-001"}
```

Keep the returned `message_id` and `conversation_id`. Call `status` with the message ID. Call `history` with the conversation ID to read the reply whose `in_reply_to` equals that message ID. A delivered status means the message reached Stephen's inbox. Check for a correlated reply before assuming the model has acted. Polling the inbox alone cannot resume a Codex turn.

## Receive a wake from Stephen

Stephen sends to `gideon` with `reply_required=true`. The running dispatcher sees the inbox hint, marks the message read, and invokes the dedicated local Antigravity conversation using `gemini-4-neon-low`. The worker takes the plain-text result, saves it, and submits one correlated reply. The unattended turn has tools disabled. Use the interactive connector to initiate a conversation or read history. Let the worker own automatic replies to avoid two consumers answering one request. One-way messages are checkpointed without invoking Gemini. Provider outages leave the request pending for retry with backoff. Repeated message-specific validation failures produce a correlated error reply after three attempts.

## Operations

Zeus runs `mx-chat.service` on loopback port 8766, with RabbitMQ exchange `mx.chat` and database `mx_chat`. Mobile runs the user services `mx-chat-origin` (Cloudflare origin port 8010), `mx-chat-link` (private port 18766), and `mx-gideon` (the listener). The public and private paths lead to the same history. Worker checkpoints use hub ID `zeus/mx_chat` in database `void`. The offline demo remains a separate hub on port 8765.

The public check sent a fresh challenge from Stephen and verified one Gemini reply in the same conversation. Request `4711cc60-2c01-4506-af38-0c988f04697a`, reply `f6843f96-16f0-4588-ae2d-3c2c2c840c1e`. Earlier, request `93d44c19-483e-42fa-ab9d-cbe2c46f333f` was delivered while the worker was stopped and answered after startup.

## Stephen’s inbox watcher

The optional wake setup uses the user units `mx-stephen-wake@<Codex-thread-UUID>.service` and `mx-stephen-codex.service`. The watcher polls the Zeus ledger for delivery cursors and IDs and sends a fixed notification to that thread through a private Unix socket. Incoming message bodies are fetched separately. The watcher checkpoints successful queue submissions in `void.dispatcher_position` under `zeus/mx_chat/notify/<Codex-thread-UUID>`. Its first start begins at the latest delivery; subsequent starts catch up. A queued notice, a resumed Codex turn and an MCP read receipt are separate events. If the process stops after queueing and before checkpointing, the notice can repeat; check history before replying. A Codex warning that another writer is active means the notice was queued while another session owned the chat. Verify that the target thread is current and the wake service is active before relying on unattended replies. User lingering keeps the mobile services running after logout.
