# API guide

## Dependency

After `mvn install`, depend on it as:

```xml
<dependency>
  <groupId>devon.mq</groupId>
  <artifactId>mq-broker</artifactId>
  <version>0.1.0</version>
</dependency>
```

## Lifecycle

```java
BrokerConfig config = BrokerConfig.fromEnvironment();

try (BrokerClient alice = new BrokerClient("alice", config)) {
    alice.open();                       // connect, declare inbox, start consuming
    alice.onMessage(message -> {
        System.out.printf("from %s: %s%n", message.sender(), message.payload());
    });
    alice.awaitShutdown();              // blocks until close()/Ctrl-C
}
```

`open()` is idempotent. `close()` is idempotent, cancels the consumer, closes
the connection, and fails any in-flight `request()` calls.

## Receiving

```java
// Default handler for everything without a type-specific handler.
alice.onMessage(message -> process(message));

// Handler selected by the message's type tag.
alice.onType("greeting", message -> System.out.println("hello!"));

// Reply to the sender; the correlation id is preserved automatically.
alice.onMessage(message -> alice.reply(message, Map.of("ok", true)));
```

Handlers must return. A handler that throws causes the message to be dropped
(`nack` without requeue). Do not call `request()` on the same client from inside
a handler: the reply is delivered on the same consumer thread, so it would
deadlock.

The handler API is:

```java
@FunctionalInterface
public interface MessageHandler {
    void handle(Message message) throws Exception;
}
```

## Sending

```java
bob.send("alice", Map.of("hello", "world"));          // JSON
bob.send("alice", "plain text");                      // text/plain
bob.send("alice", pngBytes);                          // application/octet-stream (base64 on the wire)

String id = bob.send("alice", payload,
        BrokerClient.SendOptions.defaults()
                .withType("greeting")                 // type tag
                .requireRecipient(true));             // fail if alice's inbox is not bound
```

`SendOptions` fields:

| Option | Default | Meaning |
|---|---|---|
| `type` | `null` | application-defined tag used by `onType` |
| `correlationId` | `null` | set automatically by `request()` |
| `replyTo` | sender's name | where `reply()` sends the answer |
| `requireRecipient` | `false` | publish `mandatory` and fail with `RecipientNotFound` |
| `confirmTimeout` | config value | how long to wait for broker confirmation |

`send()` returns the generated message id (also available as `message.id()` on
the receiving side, for idempotency).

## Request / reply

```java
Message reply = bob.request("alice", "ping", Duration.ofSeconds(5));
System.out.println(reply.sender() + " answered " + reply.payload());
```

`request()` generates a correlation id, publishes, and waits for a message on
the caller's own inbox carrying that id. Replies are removed from the pending
map before dispatch, so they never reach your normal handlers. If the timeout
expires, a `RequestTimeout` is thrown; a reply that arrives later is treated as
a normal message.

## Message

```java
public record Message(
    String id, String sender, String recipient, String replyTo,
    String type, String correlationId, long timestamp,
    String contentType, Object payload) {}
```

`payload` is a `Map`/`List`/scalar for JSON, a `String` for text, and a
`byte[]` for binary.

## Configuration

```java
BrokerConfig config = BrokerConfig.defaults()
        .withUrl("amqps://user:secret@broker.example.com:5671/app")
        .withPrefetch(64)
        .withMaxMessageBytes(4 * 1024 * 1024);
```

| Field | Default | Environment variable |
|---|---|---|
| `url` | `amqp://guest:guest@127.0.0.1:5672` | `MQ_BROKER_URL` |
| `exchange` | `mq.direct` | `MQ_BROKER_EXCHANGE` |
| `queuePrefix` | `mq.inbox.` | `MQ_BROKER_QUEUE_PREFIX` |
| `prefetch` | `32` | `MQ_BROKER_PREFETCH` |
| `maxMessageBytes` | `1048576` | `MQ_BROKER_MAX_MESSAGE_BYTES` |
| `confirmTimeout` | `5s` | `MQ_BROKER_CONFIRM_TIMEOUT_MS` |
| `connectTimeout` | `10s` | `MQ_BROKER_CONNECT_TIMEOUT_MS` |

Every field is validated at construction: bad URLs, reserved exchange names,
non-positive timeouts, and out-of-range prefetch fail fast.

## Other methods

| Method | Purpose |
|---|---|
| `name()` | this participant's name |
| `isOpen()` | connection currently usable |
| `deleteInbox()` | delete the durable queue and its contents (cleanup/tests) |
| `sentCount()`, `receivedCount()`, `failedCount()` | local counters |
| `awaitShutdown()` | block until `close()` |

## Command line

```bash
java -jar mq-broker.jar serve   --name alice [--echo]
java -jar mq-broker.jar send    --name bob --to alice (--body TEXT | --body-file PATH)
                                [--json] [--type T] [--require-recipient]
java -jar mq-broker.jar request --name bob --to alice (--body TEXT | --body-file PATH)
                                [--json] [--type T] [--timeout SECONDS]
java -jar mq-broker.jar inbox   --name alice [--max N]
java -jar mq-broker.jar demo
```

Common flags: `--url`, `--exchange`, `--prefix`. `--json` parses `--body` as
JSON; `--body-file` sends the file's bytes as a binary payload. Exit codes:
`0` success, `1` broker/runtime error, `2` usage error.
