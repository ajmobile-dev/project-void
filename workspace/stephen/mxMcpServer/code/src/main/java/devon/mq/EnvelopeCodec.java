package devon.mq;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.json.JsonMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.util.Base64;

/**
 * Versioned JSON envelope for the wire.
 *
 * <p>Keeping the envelope JSON (rather than opaque binary) means a message is
 * inspectable with any AMQP tool, and the {@code content_type} field tells a
 * recipient how to interpret the payload.
 */
public final class EnvelopeCodec {

    public static final int VERSION = 1;
    public static final String JSON = "application/json";
    public static final String TEXT = "text/plain";
    public static final String BINARY = "application/octet-stream";

    private final ObjectMapper mapper = JsonMapper.builder()
            .configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false)
            .build();

    public ObjectMapper mapper() {
        return mapper;
    }

    /** Content type implied by a payload's Java type. */
    public static String inferContentType(Object payload) {
        if (payload instanceof byte[] || payload instanceof ByteBuffer) {
            return BINARY;
        }
        if (payload instanceof CharSequence) {
            return TEXT;
        }
        return JSON;
    }

    public byte[] encode(Message message) {
        ObjectNode root = mapper.createObjectNode();
        root.put("v", VERSION);
        root.put("id", message.id());
        root.put("sender", message.sender());
        root.put("recipient", message.recipient());
        if (message.replyTo() != null) {
            root.put("reply_to", message.replyTo());
        }
        if (message.type() != null) {
            root.put("type", message.type());
        }
        if (message.correlationId() != null) {
            root.put("correlation_id", message.correlationId());
        }
        root.put("timestamp", message.timestamp());
        root.put("content_type", message.contentType());

        switch (message.contentType()) {
            case JSON -> root.set("payload", mapper.valueToTree(message.payload()));
            case TEXT -> {
                if (message.payload() == null) {
                    root.putNull("payload");
                } else if (message.payload() instanceof CharSequence text) {
                    root.put("payload", text.toString());
                } else {
                    throw new BrokerException.EnvelopeException(
                            "text/plain payload must be a CharSequence, got " + message.payload().getClass().getName());
                }
            }
            case BINARY -> {
                root.put("encoding", "base64");
                root.put("payload", Base64.getEncoder().encodeToString(asBytes(message.payload())));
            }
            default -> throw new BrokerException.EnvelopeException(
                    "unsupported content_type: " + message.contentType());
        }

        try {
            return mapper.writeValueAsBytes(root);
        } catch (JsonProcessingException e) {
            throw new BrokerException.EnvelopeException("failed to encode envelope", e);
        }
    }

    public Message decode(byte[] body) {
        try {
            JsonNode root = mapper.readTree(body);
            if (root == null || !root.isObject()) {
                throw new BrokerException.EnvelopeException("envelope is not a JSON object");
            }
            JsonNode version = root.get("v");
            if (version == null || !version.canConvertToInt() || version.asInt() != VERSION) {
                throw new BrokerException.EnvelopeException(
                        "unsupported envelope version: " + (version == null ? "missing" : version.asText()));
            }

            String id = requiredText(root, "id");
            String sender = requiredText(root, "sender");
            String recipient = requiredText(root, "recipient");
            String replyTo = optionalText(root, "reply_to");
            String type = optionalText(root, "type");
            String correlationId = optionalText(root, "correlation_id");

            if (!root.hasNonNull("timestamp") || !root.get("timestamp").canConvertToLong()) {
                throw new BrokerException.EnvelopeException("missing or invalid timestamp");
            }
            long timestamp = root.get("timestamp").asLong();

            String contentType = requiredText(root, "content_type");
            Object payload = decodePayload(root, contentType);

            return new Message(id, sender, recipient, replyTo, type, correlationId, timestamp, contentType, payload);
        } catch (BrokerException.EnvelopeException e) {
            throw e;
        } catch (Exception e) {
            throw new BrokerException.EnvelopeException("failed to decode envelope: " + e.getMessage(), e);
        }
    }

    private Object decodePayload(JsonNode root, String contentType) {
        JsonNode payload = root.get("payload");
        switch (contentType) {
            case JSON -> {
                if (payload == null || payload.isNull()) {
                    return null;
                }
                try {
                    return mapper.treeToValue(payload, Object.class);
                } catch (JsonProcessingException e) {
                    throw new BrokerException.EnvelopeException("invalid JSON payload", e);
                }
            }
            case TEXT -> {
                if (payload == null || payload.isNull()) {
                    return null;
                }
                if (!payload.isTextual()) {
                    throw new BrokerException.EnvelopeException("text/plain payload must be a JSON string");
                }
                return payload.asText();
            }
            case BINARY -> {
                if (payload == null || !payload.isTextual()) {
                    throw new BrokerException.EnvelopeException("binary payload must be base64 text");
                }
                if (!"base64".equals(root.path("encoding").asText())) {
                    throw new BrokerException.EnvelopeException("binary payload must declare encoding=base64");
                }
                try {
                    return Base64.getDecoder().decode(payload.asText());
                } catch (IllegalArgumentException e) {
                    throw new BrokerException.EnvelopeException("invalid base64 payload", e);
                }
            }
            default -> throw new BrokerException.EnvelopeException("unsupported content_type: " + contentType);
        }
    }

    private static String requiredText(JsonNode root, String field) {
        JsonNode node = root.get(field);
        if (node == null || !node.isTextual() || node.asText().isEmpty()) {
            throw new BrokerException.EnvelopeException("missing or empty field: " + field);
        }
        return node.asText();
    }

    private static String optionalText(JsonNode root, String field) {
        JsonNode node = root.get(field);
        if (node == null || node.isNull()) {
            return null;
        }
        if (!node.isTextual()) {
            throw new BrokerException.EnvelopeException("field '" + field + "' must be a string");
        }
        return node.asText().isEmpty() ? null : node.asText();
    }

    private static byte[] asBytes(Object payload) {
        if (payload instanceof byte[] bytes) {
            return bytes;
        }
        if (payload instanceof ByteBuffer buffer) {
            ByteBuffer copy = buffer.duplicate();
            byte[] bytes = new byte[copy.remaining()];
            copy.get(bytes);
            return bytes;
        }
        throw new BrokerException.EnvelopeException(
                "binary payload must be byte[] or ByteBuffer, got "
                        + (payload == null ? "null" : payload.getClass().getName()));
    }
}
