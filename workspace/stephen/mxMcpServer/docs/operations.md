# Operations

## Broker

Any RabbitMQ 3.13 or 4.x works. Examples:

```bash
# Debian/Ubuntu
sudo apt install rabbitmq-server
sudo systemctl enable --now rabbitmq-server

# Docker
docker run -d --name rabbitmq -p 5672:5672 rabbitmq:4
```

The default `guest`/`guest` account is restricted to localhost. For anything
other than local development, create a dedicated user and vhost:

```bash
rabbitmqctl add_vhost app
rabbitmqctl add_user mquser 'use-a-secret-manager'
rabbitmqctl set_permissions -p app mquser ".*" ".*" ".*"

export MQ_BROKER_URL='amqp://mquser:...@broker.example.com:5672/app'
```

### Rootless Podman note

The official image's entrypoint chowns its state directory, which fails under
rootless Podman (the Erlang cookie becomes unreadable). Run it as the image's
own user with a bind-mounted state directory:

```bash
podman run -d --name rabbitmq --network host --user rabbitmq \
  -v "$PWD/rabbitmq-data:/var/lib/rabbitmq:U" rabbitmq:4
```

## URL and vhost

The Java client treats a **trailing slash as an empty vhost**, which RabbitMQ
rejects with `NOT_ALLOWED - vhost  not found`. Use:

| Target vhost | URL |
|---|---|
| default `/` | `amqp://user:pass@host:5672` |
| default `/`, explicit | `amqp://user:pass@host:5672/%2F` |
| `app` | `amqp://user:pass@host:5672/app` |
| `a/b` | `amqp://user:pass@host:5672/a%2Fb` |

## TLS

```bash
MQ_BROKER_URL='amqps://user:pass@broker.example.com:5671/app'
```

Point the JVM at the trust store:

```bash
java -Djavax.net.ssl.trustStore=/etc/mq/truststore.jks \
     -Djavax.net.ssl.trustStorePassword=... \
     -jar mq-broker.jar serve --name alice
```

RabbitMQ's `guest` account does not work over the network; use a real user.

## Queues

Inboxes are durable and outlive the process by design. Inspect and clean them:

```bash
rabbitmqctl list_queues name messages consumers
rabbitmqctl delete_queue mq.inbox.alice
```

Or from Java: `client.deleteInbox()` (deletes the queue and its contents).

If a process is retired, delete its inbox; otherwise messages accumulate
forever.

## Dead letters

A handler that throws results in `basicNack(requeue=false)`: RabbitMQ drops the
message unless the queue has a dead-letter policy. To retain failures:

```bash
rabbitmqctl set_policy -p / dlx "^mq\.inbox\." \
  '{"dead-letter-exchange":"mq.dlx"}' --apply-to queues
```

Create `mq.dlx` and a bound queue for inspection before enabling the policy.
Messages dropped this way include the standard `x-death` header with the
original routing key and reason.

## Quorum queues

The client declares classic durable queues (`queueDeclare(..., null)`). Classic
queues are not replicated and do not survive loss of the node hosting them. For
broker-HA setups, declare quorum queues instead by passing
`Map.of("x-queue-type", "quorum")` as the queue arguments in
`BrokerClient.open()`. Quorum queues require a RabbitMQ cluster and a recent
version; they trade some throughput for replication.

## Monitoring

```bash
rabbitmqctl list_queues name messages messages_ready messages_unacknowledged consumers
rabbitmqctl status
```

The client logs connection loss, returned messages, handler failures and
consumer cancellation through SLF4J (`slf4j-simple` at INFO by default). Local
counters are exposed as `sentCount()`, `receivedCount()` and `failedCount()`.

Useful signals:

| Signal | Meaning |
|---|---|
| `messages_ready` growing | no consumer, or consumer slower than producers |
| `messages_unacknowledged` high | handlers are slow or stuck (prefetch 32) |
| repeated `connection lost` logs | network instability; recovery is automatic |
| `failedCount` rising | handler exceptions or undecodable messages |

## Testing

```bash
cd code
mvn test
```

Integration tests connect to `MQ_BROKER_URL` (default localhost). If no broker
is reachable they print `SKIPPING integration tests: ...` and are skipped, so
the unit suite still runs offline. To point them at a specific broker:

```bash
MQ_BROKER_URL='amqp://guest:guest@127.0.0.1:5672' mvn test
```

Verified against RabbitMQ 4.x with the Java client 5.22.0 on a JDK 27 build
targeting Java 17: 22 tests pass (15 unit, 7 integration).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `NOT_ALLOWED - vhost  not found` | URL ends with `/`; drop the slash or use `%2F` |
| `ACCESS_REFUSED - Login was refused` | Wrong credentials, or `guest` used from a non-localhost address |
| `RecipientNotFound` | Recipient never called `open()`, wrong name, or a different vhost/exchange |
| Messages accumulate in an inbox | Consumer is down, or its handler is stuck |
| Handler exceptions logged, messages vanish | Expected; configure a dead-letter exchange |
| `NotConnected` after a broker restart | Automatic recovery is reconnecting; retry the send |
| First request after a cold start is slow | JIT + broker connection warm-up; steady-state is single-digit ms locally |
