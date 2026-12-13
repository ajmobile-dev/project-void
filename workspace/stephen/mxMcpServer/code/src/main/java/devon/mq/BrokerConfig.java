package devon.mq;

import java.time.Duration;
import java.util.Objects;

/**
 * Immutable broker settings for one client.
 *
 * <p>Every field has a default; {@link #fromEnvironment()} layers the
 * {@code MQ_BROKER_*} environment variables on top of those defaults.
 */
public record BrokerConfig(
        String url,
        String exchange,
        String queuePrefix,
        int prefetch,
        int maxMessageBytes,
        Duration confirmTimeout,
        Duration connectTimeout) {

    public static final String DEFAULT_URL = "amqp://guest:guest@127.0.0.1:5672";
    public static final String DEFAULT_EXCHANGE = "mq.direct";
    public static final String DEFAULT_QUEUE_PREFIX = "mq.inbox.";
    public static final int DEFAULT_PREFETCH = 32;
    public static final int DEFAULT_MAX_MESSAGE_BYTES = 1_048_576;
    public static final Duration DEFAULT_CONFIRM_TIMEOUT = Duration.ofSeconds(5);
    public static final Duration DEFAULT_CONNECT_TIMEOUT = Duration.ofSeconds(10);

    public BrokerConfig {
        Objects.requireNonNull(url, "url");
        Objects.requireNonNull(exchange, "exchange");
        Objects.requireNonNull(queuePrefix, "queuePrefix");
        Objects.requireNonNull(confirmTimeout, "confirmTimeout");
        Objects.requireNonNull(connectTimeout, "connectTimeout");

        if (!url.startsWith("amqp://") && !url.startsWith("amqps://")) {
            throw new IllegalArgumentException("url must start with amqp:// or amqps://: " + url);
        }
        if (!exchange.matches("[A-Za-z0-9._-]{1,255}") || exchange.startsWith("amq.")) {
            throw new IllegalArgumentException(
                    "invalid exchange (1-255 chars of [A-Za-z0-9._-], not starting with 'amq.'): " + exchange);
        }
        if (queuePrefix.isBlank() || queuePrefix.length() > 180) {
            throw new IllegalArgumentException("queuePrefix must be non-blank and at most 180 characters");
        }
        if (prefetch < 1 || prefetch > 65_535) {
            throw new IllegalArgumentException("prefetch must be between 1 and 65535: " + prefetch);
        }
        if (maxMessageBytes < 1) {
            throw new IllegalArgumentException("maxMessageBytes must be positive: " + maxMessageBytes);
        }
        if (confirmTimeout.isZero() || confirmTimeout.isNegative()) {
            throw new IllegalArgumentException("confirmTimeout must be positive: " + confirmTimeout);
        }
        if (connectTimeout.isZero() || connectTimeout.isNegative()) {
            throw new IllegalArgumentException("connectTimeout must be positive: " + connectTimeout);
        }
    }

    public static BrokerConfig defaults() {
        return new BrokerConfig(
                DEFAULT_URL,
                DEFAULT_EXCHANGE,
                DEFAULT_QUEUE_PREFIX,
                DEFAULT_PREFETCH,
                DEFAULT_MAX_MESSAGE_BYTES,
                DEFAULT_CONFIRM_TIMEOUT,
                DEFAULT_CONNECT_TIMEOUT);
    }

    /**
     * Defaults overlaid with {@code MQ_BROKER_URL}, {@code MQ_BROKER_EXCHANGE},
     * {@code MQ_BROKER_QUEUE_PREFIX}, {@code MQ_BROKER_PREFETCH},
     * {@code MQ_BROKER_MAX_MESSAGE_BYTES}, {@code MQ_BROKER_CONFIRM_TIMEOUT_MS}
     * and {@code MQ_BROKER_CONNECT_TIMEOUT_MS}.
     */
    public static BrokerConfig fromEnvironment() {
        return defaults()
                .withUrl(env("MQ_BROKER_URL", DEFAULT_URL))
                .withExchange(env("MQ_BROKER_EXCHANGE", DEFAULT_EXCHANGE))
                .withQueuePrefix(env("MQ_BROKER_QUEUE_PREFIX", DEFAULT_QUEUE_PREFIX))
                .withPrefetch(envInt("MQ_BROKER_PREFETCH", DEFAULT_PREFETCH))
                .withMaxMessageBytes(envInt("MQ_BROKER_MAX_MESSAGE_BYTES", DEFAULT_MAX_MESSAGE_BYTES))
                .withConfirmTimeout(Duration.ofMillis(
                        envInt("MQ_BROKER_CONFIRM_TIMEOUT_MS", (int) DEFAULT_CONFIRM_TIMEOUT.toMillis())))
                .withConnectTimeout(Duration.ofMillis(
                        envInt("MQ_BROKER_CONNECT_TIMEOUT_MS", (int) DEFAULT_CONNECT_TIMEOUT.toMillis())));
    }

    /** The durable queue name that acts as {@code name}'s inbox. */
    public String queueFor(String name) {
        return queuePrefix + Names.requireValid(name);
    }

    public BrokerConfig withUrl(String value) {
        return new BrokerConfig(value, exchange, queuePrefix, prefetch, maxMessageBytes, confirmTimeout, connectTimeout);
    }

    public BrokerConfig withExchange(String value) {
        return new BrokerConfig(url, value, queuePrefix, prefetch, maxMessageBytes, confirmTimeout, connectTimeout);
    }

    public BrokerConfig withQueuePrefix(String value) {
        return new BrokerConfig(url, exchange, value, prefetch, maxMessageBytes, confirmTimeout, connectTimeout);
    }

    public BrokerConfig withPrefetch(int value) {
        return new BrokerConfig(url, exchange, queuePrefix, value, maxMessageBytes, confirmTimeout, connectTimeout);
    }

    public BrokerConfig withMaxMessageBytes(int value) {
        return new BrokerConfig(url, exchange, queuePrefix, prefetch, value, confirmTimeout, connectTimeout);
    }

    public BrokerConfig withConfirmTimeout(Duration value) {
        return new BrokerConfig(url, exchange, queuePrefix, prefetch, maxMessageBytes, value, connectTimeout);
    }

    public BrokerConfig withConnectTimeout(Duration value) {
        return new BrokerConfig(url, exchange, queuePrefix, prefetch, maxMessageBytes, confirmTimeout, value);
    }

    private static String env(String key, String fallback) {
        String value = System.getenv(key);
        return value == null || value.isBlank() ? fallback : value;
    }

    private static int envInt(String key, int fallback) {
        String value = System.getenv(key);
        if (value == null || value.isBlank()) {
            return fallback;
        }
        try {
            return Integer.parseInt(value.trim());
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException(key + " must be an integer, got: " + value, e);
        }
    }
}
