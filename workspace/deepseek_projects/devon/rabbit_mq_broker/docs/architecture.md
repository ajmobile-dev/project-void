# Architecture

## Topology

```
                 mq.direct (durable, direct exchange)
                /                                   \
   routing key "alice"                      routing key "bob"
              |                                   |
     [ mq.inbox.alice ]                       [ mq.inbox.bob ]
              |                                   |
          consumer                            consumer
              |                                   |
           alice                                bob
```

Each process creates a `BrokerClient` with a unique name. `open()` declares the
exchange, declares `<queuePrefix><name>` as a durable queue, binds it with the
name as routing key, and starts consuming it.

Sending to a name is one `basic.publish` to the exchange. RabbitMQ does the
routing; the sender needs no knowledge of which host the recipient is on.

## Addresses

| Concept | Value |
|---|---|
| Participant name | 1–64 chars, `[A-Za-z0-9][A-Za-z0-9._-]`, must not start with `amq.` |
| Queue | `<queuePrefix><name>` — default `mq.inbox.alice` |
| Routing key | the name itself (`alice`) |
| Reply address | `reply_to` is the sender's name, not a separate reply queue |

Names are validated on both send and receive sides of the API. A name is also
a queue name component, so the character set is deliberately conservative.

## Message lifecycle

1. `send(recipient, payload, options)` builds a `Message` with a fresh UUID, the
   sender's name, `reply_to = sender name` (unless overridden), the optional
   type and correlation id, and a timestamp.
2. `EnvelopeCodec` serialises it to JSON. The payload is classified by Java
   type: `byte[]` → `application/octet-stream` (base64 in the envelope),
   `CharSequence` → `text/plain`, anything else → `application/json`.
3. The body is checked against `maxMessageBytes` (default 1 MiB).
4. Properties are set (`message_id`, `correlation_id`, `reply_to`, `type`,
   `content_type`, `timestamp`, `delivery_mode=2`, `app_id`) and the message is
   published with publisher confirms. `requireRecipient` adds `mandatory`, so
   an unroutable message produces `RecipientNotFound` instead of disappearing.
5. The recipient's consumer decodes the envelope and either completes a pending
   request or dispatches to a type handler / default handler.
6. The message is acknowledged **after** the handler returns. A throwing
   handler results in `basicNack(requeue=false)`, i.e. the message is dropped
   unless a dead-letter policy is configured.

## Delivery semantics

| Property | Guarantee |
|---|---|
| Producer → broker | at-least-once: confirms + persistent messages + durable queues |
| Broker → consumer | at-least-once: ack after handler; unacked messages redeliver after a crash |
| Duplicates | possible (redelivery, reconnect); handlers should be idempotent via `message.id()` |
| Ordering | FIFO per inbox, because one consumer processes one inbox serially |
| Global ordering | none across inboxes |
| Offline recipient | messages accumulate in the durable inbox and are delivered on reconnect |
| Unknown recipient | silently dropped by default; `requireRecipient(true)` turns it into an error |
| Failed handler | dropped, not requeued (prevents poison-message loops); use a DLX to retain |
| Late reply | a reply that arrives after `request()` timed out is dispatched to the normal handlers |

## Threading model

Handlers run on the AMQP connection's consumer dispatch thread, one message at
a time per client. This is what preserves per-inbox order, and it means:

- A handler must not block indefinitely; it delays every message behind it.
- Do not call `request()` from inside a handler of the same client — the reply
  would need the same consumer thread, so it deadlocks. Request from normal
  code, or use a second client.
- Publishing from a handler (`reply()`) is fine; publish and consume use
  separate channels.

## Failure handling

| Failure | Result |
|---|---|
| Broker unreachable at `open()` | `BrokerException` with the underlying cause |
| Broker restarts | automatic recovery reconnects and restores exchange, queue, binding and consumer |
| Publish while disconnected | `BrokerException.NotConnected`; caller retries |
| Handler throws | logged, `nack` without requeue, `failedCount` increments |
| Undecodable envelope | logged, dropped (`nack`), `failedCount` increments |
| No handler registered | logged and acknowledged (avoids blocking the inbox) |
| Two processes use one name | they become competing consumers and split messages — not supported |

## Design decisions

- **Direct exchange instead of the default exchange.** An explicit exchange
  makes the routing policy visible and leaves room for additional bindings
  (fan-out or admin tooling) without changing queue names.
- **Durable, named inboxes.** Messages wait for a process that is temporarily
  down, at the cost of queues that persist until `deleteInbox()` is called.
- **JSON envelope.** Inspectable with any AMQP tool and easy to version; the
  cost is base64 expansion of binary payloads (~33%).
- **No requeue on handler failure.** A deterministic bug would otherwise spin
  forever; the operational answer is a dead-letter exchange, documented in
  [operations](operations.md).
- **One client per process name.** Simplicity over partition-based scaling:
  throughput per inbox is one handler thread, which is ample for control-plane
  and coordination traffic.

## Limits and scaling

- Per-inbox throughput is bounded by handler latency and `prefetch` (default 32).
- Scale by adding names/processes, not by adding consumers to one name.
- RabbitMQ clusters provide broker HA; if you need replicated queues, switch
  the queue declaration to quorum queues (see operations).
