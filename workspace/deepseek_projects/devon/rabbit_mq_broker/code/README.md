# mq-broker (code)

Maven project for the addressed messaging layer.

```
src/main/java/devon/mq/
  BrokerClient.java   connect, send, reply, request, handlers, lifecycle
  BrokerConfig.java   immutable settings + MQ_BROKER_* environment overrides
  Message.java        the decoded message
  EnvelopeCodec.java  versioned JSON envelope (JSON / text / binary payloads)
  Names.java          participant-name validation
  BrokerException.java failure types
  Main.java           CLI: serve, send, request, inbox, demo
src/test/java/devon/mq/
  EnvelopeCodecTest, NamesTest, BrokerConfigTest   unit tests
  BrokerIntegrationTest                            end-to-end, skipped if no broker
```

## Build and test

```bash
mvn package          # builds target/mq-broker.jar (shaded, runnable)
mvn test             # unit tests; integration tests skip when no broker is reachable
MQ_BROKER_URL=amqp://user:pass@host:5672/vhost mvn test   # force integration tests
```

Compilation targets Java 17. The only runtime dependencies are the RabbitMQ
Java client, Jackson, and SLF4J.
