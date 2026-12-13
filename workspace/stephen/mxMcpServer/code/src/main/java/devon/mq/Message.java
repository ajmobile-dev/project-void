package devon.mq;

import java.util.Objects;

/**
 * One addressed message.
 *
 * <p>{@code payload} is one of: a {@code byte[]} (binary), a {@link CharSequence}
 * (text), or any Jackson-serialisable value (JSON). {@code replyTo} is the
 * sender's name, so a recipient never needs an address book to answer.
 */
public record Message(
        String id,
        String sender,
        String recipient,
        String replyTo,
        String type,
        String correlationId,
        long timestamp,
        String contentType,
        Object payload) {

    public Message {
        Objects.requireNonNull(id, "id");
        Objects.requireNonNull(sender, "sender");
        Objects.requireNonNull(recipient, "recipient");
        Objects.requireNonNull(contentType, "contentType");
    }
}
