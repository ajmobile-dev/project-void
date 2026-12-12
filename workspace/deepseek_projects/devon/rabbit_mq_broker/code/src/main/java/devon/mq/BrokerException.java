package devon.mq;

import java.time.Duration;

/** Base class for every failure this library reports. All are unchecked. */
public class BrokerException extends RuntimeException {

    public BrokerException(String message) {
        super(message);
    }

    public BrokerException(String message, Throwable cause) {
        super(message, cause);
    }

    /** The client is closed, or its broker connection is currently down. */
    public static final class NotConnected extends BrokerException {
        public NotConnected(String message) {
            super(message);
        }
    }

    /** A publish with {@code requireRecipient} found no queue for that name. */
    public static final class RecipientNotFound extends BrokerException {
        public RecipientNotFound(String recipient) {
            super("no inbox is bound for recipient '" + recipient + "'");
        }
    }

    /** No reply arrived before the request timeout. */
    public static final class RequestTimeout extends BrokerException {
        public RequestTimeout(String recipient, Duration timeout) {
            super("no reply from '" + recipient + "' within " + timeout.toMillis() + " ms");
        }
    }

    /** The encoded envelope exceeds the configured limit. */
    public static final class MessageTooLarge extends BrokerException {
        public MessageTooLarge(int actualBytes, int maxBytes) {
            super("encoded message is " + actualBytes + " bytes, limit is " + maxBytes);
        }
    }

    /** The envelope is malformed, of an unknown version, or has an unknown content type. */
    public static final class EnvelopeException extends BrokerException {
        public EnvelopeException(String message) {
            super(message);
        }

        public EnvelopeException(String message, Throwable cause) {
            super(message, cause);
        }
    }

    /** The broker did not confirm a publish. */
    public static final class DeliveryFailed extends BrokerException {
        public DeliveryFailed(String message, Throwable cause) {
            super(message, cause);
        }
    }
}
