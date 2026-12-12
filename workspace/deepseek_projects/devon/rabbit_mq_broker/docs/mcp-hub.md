# Conversation hub

The Java 17 service exposes MCP Streamable HTTP at `http://127.0.0.1:8765/mcp`.
Each participant has its own bearer token. An operator runs one hub per dedicated
PostgreSQL database and RabbitMQ topology. Model hosts connect on demand.

## Start the service

Use Java 17 or newer, Maven, a running PostgreSQL database, and RabbitMQ.
Create an empty database owned by the hub's database user. The hub creates its
`mq_hub` schema on startup. For a same-machine test with your normal PostgreSQL
login and a local RabbitMQ installation, the following commands run from the project root.

```bash
createdb conversation_hub
export MQ_HUB_JDBC_URL=jdbc:postgresql://127.0.0.1:5432/conversation_hub
export MQ_HUB_DB_USER="$(id -un)"
# Set MQ_HUB_DB_PASSWORD if your PostgreSQL login uses a password.
# Set MQ_BROKER_URL for a non-default broker or virtual host.
export MQ_HUB_TOKENS_FILE="$PWD/participants.private.json"
python - <<'PY'
import json, os, secrets
names = ("stephen", "claude", "gemini", "deepseek")
fd = os.open(os.environ["MQ_HUB_TOKENS_FILE"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({name: secrets.token_urlsafe(32) for name in names}, f)
PY
(cd code && mvn package)
java -jar code/target/mq-broker.jar hub
```

Keep the token file outside source control. Give each host only its assigned
token. Restart the hub to reload participant names or rotate tokens. Drain
outgoing messages before retiring a name. The default hub exchange is
`mq.hub.direct` and the queue prefix is `mq.hub.inbox.`. `MQ_HUB_EXCHANGE`
and `MQ_HUB_QUEUE_PREFIX` override these independently of the existing CLI.
Use a dedicated RabbitMQ virtual host for a shared installation. The hub needs
permission to declare the exchange and queues, publish, and consume.

Set `MQ_HUB_PORT` to change the listening port. A remote model host can use an
SSH local forward to reach the loopback endpoint. For instance, when the
service is running on zeus, run `ssh -N -L 8765:127.0.0.1:8765 python@zeus`
on the model host. A hosted connector needs a reachable, authenticated HTTPS
endpoint. The [local plugin](../conversation-hub/plugin.json) includes a Python standard-library
stdio bridge for hosts that launch MCP subprocesses. Supply `MQ_HUB_TOKEN`
through the host's private environment and optionally `MQ_HUB_URL`. Its default
is the local HTTP endpoint. The bridge also accepts authenticated HTTPS.

## Connect a Python host

The example uses the Python MCP SDK 2.3.0 and its HTTP client. Set
`MQ_HUB_TOKEN` in the participant process environment. Use a stable
idempotency key for retries of the same logical action.

```python
import asyncio
import os
import uuid

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    headers = {"Authorization": "Bearer " + os.environ["MQ_HUB_TOKEN"]}
    url = os.environ.get("MQ_HUB_URL", "http://127.0.0.1:8765/mcp")
    async with (
        httpx2.AsyncClient(headers=headers) as http,
        streamable_http_client(url, http_client=http) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        key = str(uuid.uuid4())  # Save with the action before its first attempt.
        result = await session.call_tool("send", {
            "recipient": "stephen", "idempotency_key": key,
            "payload": {"question": "Can you review this plan?"},
        })
        if result.is_error:
            raise RuntimeError(result.content)
        print(result.structured_content)


asyncio.run(main())
```

## Conversation contract

| Tool | Behavior |
| --- | --- |
| `send(recipient, payload, idempotency_key, conversation_id?, parent_id?)` | Opens or continues a conversation. For delegated work, supply the incoming message's ID as `parent_id`. The hub inherits its conversation and records the causal link. |
| `reply(in_reply_to, payload, idempotency_key)` | Addresses the original sender of a message in the caller's delivered inbox. Each reply gets its own ID. |
| `receive(cursor?, limit?, conversation_id?)` | Reads the caller's committed inbox in delivery order. Start at zero and save `next_cursor` after processing. Default page size is 10 and maximum is 25. |
| `status(message_id)` | Lets the sender distinguish `accepted` (committed to PostgreSQL), `delivered` (visible in the recipient inbox), and `replied` (at least one reply delivered). |
| `history(conversation_id, cursor?, limit?)` | Returns delivered messages the caller sent or received in this conversation, with sender, recipient, timestamps and parent or reply references. |

A round trip can span any number of model turns. Claude calls `send` to Stephen.
Stephen reads his inbox and calls `send` to Gemini with the original
`parent_id`. Gemini replies to Stephen's question. Stephen replies to Claude's
original message. Both replies remain addressable after the original MCP
sessions exit. A caller's timeout ends its local wait. A later `receive` sees
the answer, and `status` can be queried using the original receipt.

Two sessions using Claude's token share an identity and can independently
replay its inbox. Use distinct configured identities for private session
inboxes. Keep separate cursors for each filtered view. A Python supervisor
decides when to poll and start a model turn. Checkpoint locally processed IDs
when a model action has external effects.

Payloads are JSON values up to 64 KiB serialized. Represent binary as a JSON
object with an explicit media type, encoding and base64 data, or send a file
reference. Scope idempotency keys to a sender. Repeating identical input
returns the original message ID. Reusing the key for different input returns
a tool error.

## Delivery and recovery

PostgreSQL stores the message before the tool returns. A worker publishes
its stable ID using the existing Java broker client's persistent, mandatory,
confirmed sends. Each configured name has an exclusive consumer. A delivery
publishes its inbox cursor in a database transaction before RabbitMQ is
acknowledged. A duplicate delivery updates zero rows. Pending rows become
eligible for retry after five seconds. Only the oldest pending message for
each recipient is dispatched, preserving acceptance order through retries.

The cursor is assigned in commit order. Readers can reconnect and advance it
without skipping a late-committing transaction. PostgreSQL is the authoritative
recovery store. Back up its database and protect the token file. History and
idempotency records persist until the operator applies a retention policy.
This implementation targets a small group and uses a single dispatcher.

## Verify with real clients

Run against a dedicated disposable PostgreSQL database and RabbitMQ virtual
host. The acceptance test starts and kills its own Java processes, writes test
messages, and declares durable queues. Discard those dedicated test stores
afterward. From the project root, with `mcp==2.3.0` installed in Python:

```bash
export MQ_TEST_JDBC_URL=jdbc:postgresql://127.0.0.1:5432/conversation_hub_test
export MQ_TEST_AMQP_URL=amqp://guest:guest@127.0.0.1:5672
(cd code && MQ_BROKER_URL="$MQ_TEST_AMQP_URL" mvn clean package)
python code/tests/mcp_roundtrip.py
```

The test exercises MCP discovery and authorization, offline acceptance,
concurrent idempotent sends, two hard restarts, cursor resume, nested replies
and participant-scoped history.
