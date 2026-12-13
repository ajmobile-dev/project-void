# Dispatcher checkpoints

The Python dispatcher connects directly to PostgreSQL on `zeus:5432`, database `void`, as role `void` by default. The deployed tables belong to schema `void`. Set `MX_CHECKPOINT_DSN` to a libpq connection string to select another database or role. A runtime role needs schema USAGE and SELECT, INSERT, UPDATE and DELETE on all three dispatcher tables. The Java hub continues to own its separate message store. Model hosts using only the MCP tools may implement their own checkpoint strategy.

| Object | Contents |
| --- | --- |
| `void.dispatcher_position` | Last completed delivery cursor for a (hub, actor) pair. |
| `void.dispatcher_answer` | JSON reply awaiting confirmation, keyed by hub, actor and original message UUID. |
| `void.dispatcher_failure` | Attempt count, retry deadline, reason and original message. A quarantined row is retained for operator review. |
| Local SQLite journal | A cursor per actor, pending answer text, the hub ID and per-actor promotion requests. |

Choose a stable `MX_CHECKPOINT_HUB` per durable hub inbox history. Use the same value on a replacement worker. The default is the hub base URL. Multiple independent hubs reached through the same loopback URL must use distinct IDs. A newly created hub database needs a new ID and journal. Use one active consumer per (hub, actor).

## Start and cut over

From the project's `code` directory install `requirements.txt`. Zeus already has the tables. To provision a separate checkpoint database, create schema `void` there and run `psql -v ON_ERROR_STOP=1 -f sql/dispatcher.sql` against it.

By default `python dispatcher.py --checkpoint ./mx-dispatcher.sqlite stephen gemini` attaches both actors to PostgreSQL. To roll out one actor at a time, start the updated dispatcher with its actual existing journal path and a stable hub ID. The legacy executable must relinquish each actor before the updated worker consumes it.

```bash
export MX_CHECKPOINT_HUB=void-development
python dispatcher.py --checkpoint ./mx-dispatcher.sqlite --stage stephen gemini
```

In another terminal, request a cutover for Stephen with the same file and hub ID.

```bash
python dispatcher.py --checkpoint ./mx-dispatcher.sqlite --hub-id void-development --promote stephen
```

The command records the request. An idle worker checks within about one second. A busy worker finishes its current message first. It imports its cursor and any pending answer in one PostgreSQL transaction. For a legacy answer without actor metadata it matches the message UUID against the actor's next inbox entry. Promotion persists across restarts, including launches with `--stage`. A failed or ambiguous import leaves the local copy intact and the affected actor retries. Other actors continue. Use these queries on Zeus to verify the imported state.

```sql
SELECT hub, actor, cursor FROM void.dispatcher_position ORDER BY hub, actor;
SELECT hub, actor, message_id, cursor FROM void.dispatcher_answer ORDER BY hub, actor, cursor;
```

## Delivery and recovery

1. Receive after the completed cursor. For a required reply, check the local journal and PostgreSQL for an existing answer before invoking the handler.
2. Save a new answer in SQLite first, then in PostgreSQL. Submit it through MCP using the original message's deterministic reply key.
3. When the hub accepts the reply, advance the PostgreSQL cursor and delete its pending answer together. Mirror completion to SQLite afterward. A one-way message checkpoints after its handler returns.
4. On restart, reconcile at the PostgreSQL cursor. Discard completed journal entries and retry pending replies with the same key. If an existing primary cursor is behind the local one, the worker pauses and retries. Verify the hub ID, database restore history and single ownership before resolving divergent cursors.

An outage on Zeus can leave the only copy of a generated reply on the original disk. Recover that journal before handing the actor to another host. Once the primary has the answer, a replacement host can resume with the same hub ID and an empty journal. Keep both databases backed up. A process crash before the first local save can repeat inference. Deduplicate any side effects of one-way handlers by message ID. Each actor awaits its own commits, and a dedicated thread handles SQLite operations for the process.

## Regression test

Run the existing `tests/mcp_roundtrip.py` acceptance test with disposable hub and broker stores as described in `development.md`. Also set `MX_TEST_CHECKPOINT_DSN` to a disposable PostgreSQL database with the checkpoint tables installed. The additional test locks a checkpoint table, terminates its own worker connection, and simulates losing a successful reply acknowledgment. It checks independent actor progress, legacy import, idle live promotion, same-host restart, and recovery on a replacement host. The test uses local callbacks.

## Handler failures and quarantine

Apply the current `code/sql/dispatcher.sql` before upgrading workers. Grant runtime roles access to the new failure table alongside the cursor and answer tables. The SQLite journal upgrades on open. The staged worker uses SQLite until promotion imports its failure records.

Raise `MessageRejected` for an input-specific failure. Callback validation errors (`ValueError`, `TypeError`, `KeyError`, or recursive JSON), invalid JSON return values and oversized replies also consume the three-attempt budget. The dispatcher persists the attempt and next retry time. It holds the head of the actor's inbox during retries. A terminal required request receives a correlated `dispatcher_quarantined` error payload; the hub reports the reply as delivered. The cursor advance and quarantine flag commit atomically. One-way failures are quarantined without sending a reply.

Use `ProviderUnavailable` for a provider-wide failure. Transport, storage and unclassified exceptions retry from the saved cursor with exponential backoff and jitter (first delay 2.5–5 seconds, maximum 300 seconds). They leave the message-specific attempt count unchanged. An actor's outage delay restarts after a process restart. Its message-specific attempts and deadline survive restarts.

Inspect `void.dispatcher_failure` by hub, actor and message_id. A quarantined row contains the original envelope. After correcting the cause and checking external side effects, the original sender may issue a new send with the original payload, recipient and conversation ID and a fresh idempotency key. Leave the cursor in place. The new request gets its own receipt and the original quarantine remains available for review.

The stdio bridge expects `application/json` on HTTP 200. An SSE stream, HTML or missing media type produces a JSON-RPC error immediately and the bridge continues reading stdin. Use the native Streamable HTTP client for SSE responses.

## Session lifetime and retry behavior

The dispatcher sends an MCP ping every 120 seconds from a task on the worker's existing session. The handler must yield to the event loop. Move blocking calls to a worker thread, as Gideon's agent does. The periodic inbox poll still catches missed events. A temporary ping failure leaves the session up.

Handler errors, checkpoint outages and ambiguous reply acknowledgments retry from durable state inside that session. A cached reply uses its original idempotency key. A confirmed invalid session or closed stream requires reconnection. A new registration cannot recover messages from an expired registration. Check for pending work before intentionally restarting a single-session worker.

If the original sender has departed, the hub rejects the reply even if another client has since claimed that name. For this terminal refusal the dispatcher records a quarantined failure with reason “Reply target disconnected”. Its message contains the original request and generated reply under `request` and `reply`. An already quarantined input retains its original failure record. The worker advances after persisting the failure, so later items can run. Treat this record as private and do not replay it to a new holder automatically.

For isolated acceptance testing, forward mobile loopback port 8767 to the disposable Zeus hub on port 8767 with `MQ_HUB_IDLE_SECONDS=5` and `MQ_HUB_SWEEP_SECONDS=1`. Run `/python/.venv/bin/python tests/dispatcher_stage.py` from the code directory. It uses test-only actors, a temporary SQLite journal, one-second pings and an eight-second handler. Expect an intentional provider failure and a quarantine warning before PASS.
