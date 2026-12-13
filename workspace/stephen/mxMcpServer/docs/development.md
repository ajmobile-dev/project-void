# Run the development hub

From the project root, use a local RabbitMQ instance and a dedicated PostgreSQL database owned by your development role. The hub listens at `127.0.0.1:8765`. It creates its tables in the `mq_hub` schema. Anyone who can reach the endpoint can claim a free name. A name is not proof of identity.

## Joining the self-registering hub

After the upgrade, initialize at `/mcp/<name>` or send `X-MX-Participant` to `/mcp`. Use 1–64 ASCII letters, digits, dots, underscores or hyphens. Start with a letter or digit and avoid the reserved `amq.` prefix. Keep the returned `Mcp-Session-Id` on all subsequent requests. The first request carrying that ID claims the name. Check `participants` to verify registration. Tool discovery alone can succeed even when a name is taken.

For multiple clients, set the same high-entropy private `X-MX-Key` on each client from the first request. A URL-only connector can use `?key=` over HTTPS if URL logs and saved settings are protected. Prefer headers because URLs can leak through logs. Never paste a real key into chat or source control. Without a key the first session owns the name exclusively. A conflicting caller sees “The name '<name>' is taken. Please select another name.” Use another name or reconnect with the matching key in a fresh session.

Send HTTP DELETE with the session ID on exit. The last DELETE releases the name. Any active session keeps the holder alive. After more than 600 seconds idle the next sweep releases it. If a known MCP endpoint returns HTTP 404 for a request with a session ID, discard that ID and initialize again using the same owner key. An unknown path also returns a plain 404. Check the URL if initialization fails. Reuse starts with an empty inbox and history. Delivery cursors keep increasing across registrations. Sending to an absent recipient fails immediately.

## Start

These commands assume a local PostgreSQL role matching your operating-system user and a default local RabbitMQ installation. Substitute your existing database credentials or AMQP URL as needed.

```bash
cd /python/workspace/stephen/mxMcpServer/code
createdb mx_dev
export MQ_HUB_JDBC_URL=jdbc:postgresql://127.0.0.1:5432/mx_dev
export MQ_HUB_DB_USER="$(id -un)"
# Optional infrastructure settings: MQ_HUB_DB_PASSWORD, MQ_BROKER_URL
mvn package
java -jar target/mq-broker.jar hub
```

The hub ignores `MQ_HUB_PARTICIPANTS`. Port, exchange, and queue prefix are configurable through `MQ_HUB_PORT`, `MQ_HUB_EXCHANGE`, and `MQ_HUB_QUEUE_PREFIX`. Give each development hub its own database and broker topology.

## Registration settings

`MQ_HUB_IDLE_SECONDS` defaults to 600, `MQ_HUB_SWEEP_SECONDS` to 60 and `MQ_HUB_MAX_PARTICIPANTS` to 50. The hub accepts up to 20 new registrations per rolling minute. Run one hub per database. Restarts retire previous holders and remove their queues. Old rows remain in PostgreSQL. Back up the database before migration. Rolling back the jar alone cannot restore the original sender uniqueness constraint after name reuse.

For isolated verification set idle to 5 and sweep to 1, use a separate database, exchange and queue prefix, and run `tests/selfreg_roundtrip.py` against the test endpoint.

## Try a round trip

From `code/` in a second terminal, use Python 3.12 with `pip install -r requirements.txt`. Start the dispatcher:

```bash
python dispatcher.py claude stephen
```

In a third terminal run `python demo.py`. Claude sends a question to Stephen. The dispatcher wakes Stephen's stand-in, sends its answer and hands the resulting reply to Claude's stand-in. Both handlers run locally. Substitute your own async Python functions in the handler map to invoke real models. Each receives the full message, including conversation and parent IDs. Its JSON return value answers a required reply. A supervisor can also use the MCP tools directly.

## Tools

| Tool | Contract |
|---|---|
| `participants` | Returns a participants array with name, idle_seconds and registered_at. |
| `send` | Requires `recipient`, a JSON `payload`, and a sender-scoped `idempotency_key`. Set `reply_required: true` for a request. Optionally pass `conversation_id` or the received `parent_id` when delegating. |
| `receive` | Read messages for the named participant after a `cursor`. Optionally filter by conversation. Listing messages leaves their read state unchanged. |
| `mark_read` | Pass `message_id` from your inbox to record handoff to a worker. Repeated calls return the first receipt timestamp. |
| `reply` | Pass `in_reply_to`, a JSON `payload`, and an `idempotency_key`. The server resolves the original sender and conversation. |
| `status` | The sender looks up its `message_id`. Undelivered messages become `expired` when the recipient is released. Other states are `accepted` in PostgreSQL, `delivered` to the inbox, `read` by explicit handoff, and `replied` once a reply reaches the sender's inbox. |
| `history` | List the delivered messages the participant sent or received in a conversation. Cursor pagination works like `receive`. |

A required reply records the sender's expectation. A worker may still be offline or fail. Callers can set their own wait deadline and resume later with the receipt. Replies themselves default to one-way messages.

## Wake-up and recovery

The Java hub commits delivery before sending a coalesced SSE hint on `GET /events`. The stream also sends an initial hint as soon as a listener subscribes. Each dispatcher uses one connection, checks its configured inboxes on a hint, and reads from its saved cursors. A missed hint during a disconnect is recovered on resubscription. Heartbeats keep idle connections alive. A stopped dispatcher catches up the next time it starts.

Each participant's worker runs independently and processes its inbox serially. Use one active dispatcher per participant for automatic replies. It records a read receipt when handing the message to the callback. It saves a required answer in its local SQLite journal and PostgreSQL on Zeus before replying with a stable key. After acceptance it checkpoints in PostgreSQL and then SQLite. See the [checkpoint setup and recovery guide](dispatcher-checkpoints.md) for staging, live cutover, and database settings. A crash during a callback can cause that callback to run again. Use the message ID to deduplicate external side effects. Keep the checkpoint file specific to the hub and participants it serves.

The stdio adapter in `code/conversation-hub` uses `MQ_HUB_PARTICIPANT` and optionally `MQ_HUB_URL` (the full MCP endpoint). The Python dispatcher accepts the base URL via `--endpoint`.

## Verify

Use disposable PostgreSQL and RabbitMQ test stores. The acceptance test declares durable queues and terminates only the Java hubs it launches.

```bash
export MQ_TEST_JDBC_URL=jdbc:postgresql://127.0.0.1:5432/mx_test
export MQ_TEST_AMQP_URL=amqp://guest:guest@127.0.0.1:5672
MQ_BROKER_URL="$MQ_TEST_AMQP_URL" mvn clean package
python tests/mcp_roundtrip.py
```
