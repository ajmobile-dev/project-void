# Wire protocol (envelope v1)

The AMQP body is a UTF-8 JSON object. The AMQP properties duplicate the
routing-relevant fields so generic AMQP tools can route and correlate without
decoding the body.

## Fields

| Field | Type | Required | Meaning |
|---|---|---|---|
| `v` | integer | yes | envelope version; currently `1` |
| `id` | string | yes | unique message id (UUID) |
| `sender` | string | yes | sender's participant name |
| `recipient` | string | yes | recipient's participant name |
| `reply_to` | string | no | where to send a reply; normally the sender's name |
| `type` | string | no | application-defined type tag |
| `correlation_id` | string | no | ties a reply to a request |
| `timestamp` | integer | yes | sender's wall clock, epoch milliseconds |
| `content_type` | string | yes | `application/json`, `text/plain`, or `application/octet-stream` |
| `encoding` | string | for binary | must be `base64` |
| `payload` | any | yes (may be `null`) | the application payload |

## Encodings

**JSON** — the payload is a JSON value:

```json
{
  "v": 1,
  "id": "6f1c1e0e-6a6e-4a4e-9d6d-2f7f0f6a9b1c",
  "sender": "bob",
  "recipient": "alice",
  "reply_to": "bob",
  "type": "greeting",
  "correlation_id": "3d2b8a54-0e6f-4a3e-9a5e-1c2d3e4f5a6b",
  "timestamp": 1764880000000,
  "content_type": "application/json",
  "payload": {"hello": "world", "n": 7}
}
```

**Text** — `content_type` is `text/plain` and `payload` is a JSON string:

```json
{
  "v": 1,
  "id": "...",
  "sender": "bob",
  "recipient": "alice",
  "timestamp": 1764880000000,
  "content_type": "text/plain",
  "payload": "hello"
}
```

**Binary** — `content_type` is `application/octet-stream`, `encoding` is
`base64`, and `payload` is the base64 string:

```json
{
  "v": 1,
  "id": "...",
  "sender": "bob",
  "recipient": "alice",
  "timestamp": 1764880000000,
  "content_type": "application/octet-stream",
  "encoding": "base64",
  "payload": "AAEC/w=="
}
```

## AMQP properties

| Property | Envelope field |
|---|---|
| `message_id` | `id` |
| `correlation_id` | `correlation_id` |
| `reply_to` | `reply_to` |
| `type` | `type` |
| `content_type` | `content_type` |
| `timestamp` | `timestamp` (as a `Date`) |
| `delivery_mode` | `2` (persistent) |
| `app_id` | `sender` |

## Validation

A recipient rejects the message (nack, no requeue, counted as failed) if:

- the body is not a JSON object,
- `v` is missing or not `1`,
- a required field is missing/empty or has the wrong type,
- `content_type` is unknown,
- a binary payload lacks `encoding: "base64"` or contains invalid base64.

Unknown extra fields are ignored, so new optional fields can be added without
bumping the version. Any incompatible change (removed field, changed meaning)
must bump `v`.

## Versioning rules

- Adding optional fields: keep `v = 1`.
- Changing required fields or payload semantics: bump `v`; old clients reject
  the new envelope with a clear `EnvelopeException` instead of misreading it.
