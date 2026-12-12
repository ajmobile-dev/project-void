# mq-broker

Addressed, point-to-point messaging for a group of processes, built on RabbitMQ.

Every participant has a **name** and a durable **inbox**. A sender publishes to a
recipient's name; the message carries the sender's name and a `reply_to`
address, so the recipient can answer without any directory lookup. Payloads can
be JSON, text, or arbitrary bytes.

- **Code:** [`code/`](code/) — Java 17, Maven, shaded executable jar
- **Documentation:** [`docs/`](docs/)

## MCP conversation hub

The Java service gives Python model hosts a shared inbox and durable conversation
history. It exposes `send`, `receive`, `reply`, `status`, and `history` through
MCP Streamable HTTP. See the [hub setup, client example and recovery test](docs/mcp-hub.md).

## Quick start

Prerequisite: a RabbitMQ broker (3.13 or 4.x) reachable from the process.

```bash
cd code
mvn package

# In-process two-participant round trip:
java -jar target/mq-broker.jar demo

# Or run participants separately:
java -jar target/mq-broker.jar serve --name alice --echo
java -jar target/mq-broker.jar request --name bob --to alice --body "ping"
```

The default broker URL is `amqp://guest:guest@127.0.0.1:5672` (default vhost,
no trailing slash). Override it with `--url` or `MQ_BROKER_URL`.

## What it does

| Concern | Behaviour |
|---|---|
| Addressing | direct exchange `mq.direct`, routing key = recipient name |
| Inbox | durable queue `mq.inbox.<name>` (classic), survives broker restarts |
| Envelope | versioned JSON with sender, recipient, `reply_to`, correlation id, type, timestamp |
| Payloads | JSON value, `String` (text/plain), or `byte[]` (base64 on the wire) |
| Send reliability | publisher confirms, persistent messages |
| Receive reliability | manual ack after the handler returns; failures are dropped, not requeued |
| Request/reply | `request()` correlates replies automatically; `reply()` preserves the correlation id |
| Reconnect | RabbitMQ automatic connection and topology recovery |

## Documentation

- [Architecture](docs/architecture.md) — topology, lifecycle, delivery semantics, failure modes
- [Protocol](docs/protocol.md) — the wire envelope and AMQP property mapping
- [API guide](docs/api.md) — Java API and CLI reference
- [Operations](docs/operations.md) — broker setup, security, dead letters, troubleshooting

## Status

22 tests (15 unit, 7 integration) pass against RabbitMQ 4.x. See
[`docs/operations.md`](docs/operations.md) for how the integration tests are run.
