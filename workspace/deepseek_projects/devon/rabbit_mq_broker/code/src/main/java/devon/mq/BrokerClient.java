package devon.mq;

import com.rabbitmq.client.AMQP;
import com.rabbitmq.client.BuiltinExchangeType;
import com.rabbitmq.client.Channel;
import com.rabbitmq.client.Connection;
import com.rabbitmq.client.ConnectionFactory;
import com.rabbitmq.client.Delivery;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.time.Duration;
import java.util.Date;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.LongAdder;

/**
 * One participant in a group of processes.
 *
 * <p>A client owns a durable queue ({@code <queuePrefix><name>}) bound to a
 * direct exchange with its own name as the routing key. Sending to a name
 * publishes to that binding; the recipient's client consumes its queue and
 * hands each message to the registered handler.
 *
 * <p>Threading: consumer callbacks and therefore handlers run on the AMQP
 * connection's dispatch thread for this client, one message at a time. That
 * preserves per-inbox FIFO order but means a handler must not block waiting on
 * something that can only be produced by another callback on the same client
 * (for example calling {@link #request} from inside a handler is a deadlock).
 */
public final class BrokerClient implements AutoCloseable {

    private static final Logger LOG = LoggerFactory.getLogger(BrokerClient.class);

    /** Receives one message. Throwing causes the message to be dropped (no requeue). */
    @FunctionalInterface
    public interface MessageHandler {
        void handle(Message message) throws Exception;
    }

    /**
     * Optional per-send settings.
     *
     * @param type             free-form type tag, e.g. {@code "greeting"}
     * @param correlationId    ties a reply to a request; set automatically by {@link #request}
     * @param replyTo          address for replies; defaults to this client's name
     * @param requireRecipient fail with {@link BrokerException.RecipientNotFound} if no inbox is bound
     * @param confirmTimeout   overrides {@link BrokerConfig#confirmTimeout()}
     */
    public record SendOptions(
            String type,
            String correlationId,
            String replyTo,
            boolean requireRecipient,
            Duration confirmTimeout) {

        public SendOptions {
            if (confirmTimeout != null && (confirmTimeout.isZero() || confirmTimeout.isNegative())) {
                throw new IllegalArgumentException("confirmTimeout must be positive: " + confirmTimeout);
            }
        }

        public static SendOptions defaults() {
            return new SendOptions(null, null, null, false, null);
        }

        public SendOptions withType(String value) {
            return new SendOptions(value, correlationId, replyTo, requireRecipient, confirmTimeout);
        }

        public SendOptions withCorrelationId(String value) {
            return new SendOptions(type, value, replyTo, requireRecipient, confirmTimeout);
        }

        public SendOptions withReplyTo(String value) {
            return new SendOptions(type, correlationId, value, requireRecipient, confirmTimeout);
        }

        public SendOptions requireRecipient(boolean value) {
            return new SendOptions(type, correlationId, replyTo, value, confirmTimeout);
        }

        public SendOptions withConfirmTimeout(Duration value) {
            return new SendOptions(type, correlationId, replyTo, requireRecipient, value);
        }
    }

    private final String name;
    private final BrokerConfig config;
    private final EnvelopeCodec codec = new EnvelopeCodec();

    private final Map<String, MessageHandler> typeHandlers = new ConcurrentHashMap<>();
    private final Map<String, CompletableFuture<Message>> pendingRequests = new ConcurrentHashMap<>();
    private final Set<String> returnedMessageIds = ConcurrentHashMap.newKeySet();
    private final LongAdder sentCount = new LongAdder();
    private final LongAdder receivedCount = new LongAdder();
    private final LongAdder failedCount = new LongAdder();
    private final CountDownLatch shutdown = new CountDownLatch(1);
    private final Object publishLock = new Object();

    private volatile MessageHandler defaultHandler;
    private volatile Connection connection;
    private volatile Channel publishChannel;
    private volatile Channel consumeChannel;
    private volatile String consumerTag;
    private volatile boolean closed;

    public BrokerClient(String name) {
        this(name, BrokerConfig.fromEnvironment());
    }

    public BrokerClient(String name, BrokerConfig config) {
        this.name = Names.requireValid(name);
        this.config = Objects.requireNonNull(config, "config");
    }

    public String name() {
        return name;
    }

    public BrokerConfig config() {
        return config;
    }

    /**
     * Connect, declare the exchange and this client's inbox, and start consuming.
     *
     * <p>Automatic connection recovery is enabled: after a broker restart or a
     * network blip the client reconnects and the topology and consumer are
     * restored. Messages published while the connection is down fail with
     * {@link BrokerException.NotConnected}; the caller decides whether to retry.
     */
    public void open() {
        open(false, true);
    }

    /** Reserve this inbox for a single consumer. Configure the handler before opening. */
    public void openExclusive() {
        open(true, true);
    }

    /** Open a sender without registering a competing inbox consumer. */
    public void openPublisher() {
        open(false, false);
    }

    private synchronized void open(boolean exclusive, boolean consuming) {
        if (closed) {
            throw new BrokerException.NotConnected("client '" + name + "' is closed");
        }
        if (isOpen()) {
            return;
        }

        ConnectionFactory factory = new ConnectionFactory();
        try {
            factory.setUri(config.url());
        } catch (Exception e) {
            throw new BrokerException("invalid broker URL", e);
        }
        factory.setAutomaticRecoveryEnabled(true);
        factory.setTopologyRecoveryEnabled(true);
        factory.setNetworkRecoveryInterval(2_000);
        factory.setConnectionTimeout((int) config.connectTimeout().toMillis());

        try {
            Connection newConnection = factory.newConnection();
            this.connection = newConnection;
            newConnection.addShutdownListener(cause -> {
                if (!closed) {
                    LOG.warn("client '{}' lost its broker connection: {}", name, cause.getMessage());
                }
            });

            Channel publisher = newConnection.createChannel();
            this.publishChannel = publisher;
            publisher.confirmSelect();
            publisher.addReturnListener(returned -> {
                String messageId = returned.getProperties() == null
                        ? null
                        : returned.getProperties().getMessageId();
                if (messageId != null) {
                    returnedMessageIds.add(messageId);
                }
                LOG.warn("broker returned message (replyCode={}, replyText={}, routingKey={})",
                        returned.getReplyCode(), returned.getReplyText(), returned.getRoutingKey());
            });

            publisher.exchangeDeclare(config.exchange(), BuiltinExchangeType.DIRECT, true);
            if (!consuming) {
                return;
            }
            Channel consumer = newConnection.createChannel();
            this.consumeChannel = consumer;
            consumer.basicQos(config.prefetch());
            String queue = config.queueFor(name);
            consumer.queueDeclare(queue, true, false, false, null);
            consumer.queueBind(queue, config.exchange(), name);
            String tag = consumer.basicConsume(queue, false, "", false, exclusive, null, this::onDelivery, this::onCancel);

            this.consumerTag = tag;
            LOG.info("client '{}' listening on queue '{}'", name, queue);
        } catch (IOException | TimeoutException e) {
            closeQuietly(connection);
            throw new BrokerException("failed to open client '" + name + "'", e);
        }
    }

    /**
     * Publish one message to {@code recipient}.
     *
     * @return the generated message id
     */
    public String send(String recipient, Object payload) {
        return send(recipient, payload, SendOptions.defaults());
    }

    public String send(String recipient, Object payload, SendOptions options) {
        Objects.requireNonNull(options, "options");
        ensureOpen();
        String target = Names.requireValid(recipient);
        String messageId = UUID.randomUUID().toString();
        String contentType = EnvelopeCodec.inferContentType(payload);
        String replyTo = options.replyTo() != null ? options.replyTo() : name;
        long now = System.currentTimeMillis();

        Message message = new Message(
                messageId, name, target, replyTo, options.type(), options.correlationId(),
                now, contentType, payload);

        byte[] body = codec.encode(message);
        if (body.length > config.maxMessageBytes()) {
            throw new BrokerException.MessageTooLarge(body.length, config.maxMessageBytes());
        }

        AMQP.BasicProperties properties = new AMQP.BasicProperties.Builder()
                .messageId(messageId)
                .timestamp(new Date(now))
                .deliveryMode(2)
                .contentType(contentType)
                .type(options.type())
                .correlationId(options.correlationId())
                .replyTo(replyTo)
                .appId(name)
                .build();

        Duration confirmTimeout = options.confirmTimeout() != null
                ? options.confirmTimeout()
                : config.confirmTimeout();

        synchronized (publishLock) {
            try {
                returnedMessageIds.remove(messageId);
                publishChannel.basicPublish(
                        config.exchange(), target, options.requireRecipient(), properties, body);
                publishChannel.waitForConfirmsOrDie(confirmTimeout.toMillis());
            } catch (IOException e) {
                throw new BrokerException.DeliveryFailed("publish to '" + target + "' failed", e);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new BrokerException.DeliveryFailed("interrupted while waiting for publish confirmation", e);
            } catch (TimeoutException e) {
                throw new BrokerException.DeliveryFailed(
                        "broker did not confirm the publish within " + confirmTimeout, e);
            }
        }

        sentCount.increment();
        if (options.requireRecipient() && returnedMessageIds.remove(messageId)) {
            throw new BrokerException.RecipientNotFound(target);
        }
        return messageId;
    }

    /** Reply to the sender of {@code request}, preserving its correlation id. */
    public void reply(Message request, Object payload) {
        reply(request, payload, null);
    }

    public void reply(Message request, Object payload, String type) {
        Objects.requireNonNull(request, "request");
        if (request.replyTo() == null) {
            throw new BrokerException("message '" + request.id() + "' has no reply_to address");
        }
        send(request.replyTo(), payload, SendOptions.defaults()
                .withType(type)
                .withCorrelationId(request.correlationId()));
    }

    /**
     * Send and wait for a correlated reply.
     *
     * <p>Must not be called from inside a handler on the same client: the reply
     * is delivered on this client's single consumer thread.
     */
    public Message request(String recipient, Object payload, Duration timeout) {
        return request(recipient, payload, null, timeout);
    }

    public Message request(String recipient, Object payload, String type, Duration timeout) {
        Objects.requireNonNull(timeout, "timeout");
        if (timeout.isZero() || timeout.isNegative()) {
            throw new IllegalArgumentException("timeout must be positive: " + timeout);
        }

        String correlationId = UUID.randomUUID().toString();
        CompletableFuture<Message> future = new CompletableFuture<>();
        pendingRequests.put(correlationId, future);
        try {
            send(recipient, payload, SendOptions.defaults()
                    .withType(type)
                    .withCorrelationId(correlationId));
            return future.get(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (TimeoutException e) {
            throw new BrokerException.RequestTimeout(recipient, timeout);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new BrokerException("interrupted while waiting for a reply from '" + recipient + "'", e);
        } catch (ExecutionException e) {
            throw new BrokerException("request to '" + recipient + "' failed", e.getCause());
        } finally {
            pendingRequests.remove(correlationId);
        }
    }

    /** Register the handler used when no type-specific handler matches. */
    public void onMessage(MessageHandler handler) {
        this.defaultHandler = Objects.requireNonNull(handler, "handler");
    }

    /** Register a handler for messages whose {@code type} equals {@code type}. */
    public void onType(String type, MessageHandler handler) {
        Objects.requireNonNull(type, "type");
        if (type.isBlank()) {
            throw new IllegalArgumentException("type must not be blank");
        }
        typeHandlers.put(type, Objects.requireNonNull(handler, "handler"));
    }

    /** Block until {@link #close()} is called. */
    public void awaitShutdown() {
        try {
            shutdown.await();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    /** Delete this client's durable inbox and everything queued in it. */
    public void deleteInbox() {
        ensureOpen();
        try {
            if (consumerTag != null) {
                consumeChannel.basicCancel(consumerTag);
                consumerTag = null;
            }
            consumeChannel.queueDelete(config.queueFor(name));
        } catch (IOException e) {
            throw new BrokerException.DeliveryFailed("failed to delete inbox for '" + name + "'", e);
        }
    }

    public boolean isOpen() {
        Connection current = connection;
        Channel currentPublisher = publishChannel;
        return !closed
                && current != null && current.isOpen()
                && currentPublisher != null && currentPublisher.isOpen();
    }

    public boolean isConsuming() {
        Channel consumer = consumeChannel;
        return isOpen() && consumer != null && consumer.isOpen() && consumerTag != null;
    }

    public long sentCount() {
        return sentCount.sum();
    }

    public long receivedCount() {
        return receivedCount.sum();
    }

    public long failedCount() {
        return failedCount.sum();
    }

    @Override
    public synchronized void close() {
        if (closed) {
            return;
        }
        closed = true;

        if (consumerTag != null && consumeChannel != null && consumeChannel.isOpen()) {
            try {
                consumeChannel.basicCancel(consumerTag);
            } catch (IOException e) {
                LOG.debug("failed to cancel consumer '{}'", consumerTag, e);
            }
            consumerTag = null;
        }
        closeQuietly(publishChannel);
        closeQuietly(consumeChannel);
        closeQuietly(connection);

        BrokerException.NotConnected closedError =
                new BrokerException.NotConnected("client '" + name + "' was closed");
        pendingRequests.values().forEach(future -> future.completeExceptionally(closedError));
        pendingRequests.clear();

        shutdown.countDown();
        LOG.info("client '{}' closed", name);
    }

    private void onDelivery(String ignoredTag, Delivery delivery) {
        long deliveryTag = delivery.getEnvelope().getDeliveryTag();
        Message message;
        try {
            message = codec.decode(delivery.getBody());
        } catch (RuntimeException e) {
            failedCount.increment();
            LOG.error("client '{}' dropping an undecodable message: {}", name, e.getMessage());
            nack(deliveryTag);
            return;
        }

        if (!name.equals(message.recipient())) {
            LOG.warn("client '{}' received a message addressed to '{}'", name, message.recipient());
        }

        CompletableFuture<Message> waiter = message.correlationId() == null
                ? null
                : pendingRequests.remove(message.correlationId());
        if (waiter != null) {
            receivedCount.increment();
            waiter.complete(message);
            ack(deliveryTag);
            return;
        }

        MessageHandler handler = message.type() == null ? null : typeHandlers.get(message.type());
        if (handler == null) {
            handler = defaultHandler;
        }
        if (handler == null) {
            receivedCount.increment();
            LOG.warn("client '{}' has no handler for message type '{}' from '{}'; acknowledging",
                    name, message.type(), message.sender());
            ack(deliveryTag);
            return;
        }

        try {
            handler.handle(message);
            receivedCount.increment();
            ack(deliveryTag);
        } catch (Exception e) {
            failedCount.increment();
            LOG.error("client '{}' handler failed for message '{}' from '{}'; dropping the message",
                    name, message.id(), message.sender(), e);
            nack(deliveryTag);
        }
    }

    private void onCancel(String tag) {
        consumerTag = null;
        LOG.warn("client '{}' consumer '{}' was cancelled by the broker", name, tag);
    }

    private void ack(long deliveryTag) {
        try {
            consumeChannel.basicAck(deliveryTag, false);
        } catch (IOException e) {
            LOG.warn("client '{}' failed to acknowledge a message", name, e);
        }
    }

    private void nack(long deliveryTag) {
        try {
            consumeChannel.basicNack(deliveryTag, false, false);
        } catch (IOException e) {
            LOG.warn("client '{}' failed to reject a message", name, e);
        }
    }

    private void ensureOpen() {
        if (closed) {
            throw new BrokerException.NotConnected("client '" + name + "' is closed");
        }
        if (!isOpen()) {
            throw new BrokerException.NotConnected(
                    "client '" + name + "' is not connected; call open() first");
        }
    }

    private static void closeQuietly(AutoCloseable closeable) {
        if (closeable == null) {
            return;
        }
        try {
            closeable.close();
        } catch (Exception e) {
            LOG.debug("ignoring close failure", e);
        }
    }
}
