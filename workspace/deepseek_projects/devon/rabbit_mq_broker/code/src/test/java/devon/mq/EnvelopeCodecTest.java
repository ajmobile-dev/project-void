package devon.mq;

import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class EnvelopeCodecTest {

    private final EnvelopeCodec codec = new EnvelopeCodec();

    private static Message message(Object payload, String contentType) {
        return new Message("id-1", "bob", "alice", "bob", "greeting", "corr-1",
                1_700_000_000_000L, contentType, payload);
    }

    @Test
    void jsonRoundTrip() {
        Map<String, Object> payload = Map.of(
                "text", "hello",
                "n", 7,
                "flag", true,
                "list", List.of(1, 2, 3));

        Message decoded = codec.decode(codec.encode(message(payload, EnvelopeCodec.JSON)));

        assertEquals("id-1", decoded.id());
        assertEquals("bob", decoded.sender());
        assertEquals("alice", decoded.recipient());
        assertEquals("bob", decoded.replyTo());
        assertEquals("greeting", decoded.type());
        assertEquals("corr-1", decoded.correlationId());
        assertEquals(1_700_000_000_000L, decoded.timestamp());
        assertEquals(EnvelopeCodec.JSON, decoded.contentType());
        assertInstanceOf(Map.class, decoded.payload());
        Map<?, ?> map = (Map<?, ?>) decoded.payload();
        assertEquals("hello", map.get("text"));
        assertEquals(7, ((Number) map.get("n")).intValue());
        assertEquals(true, map.get("flag"));
        assertEquals(List.of(1, 2, 3), map.get("list"));
    }

    @Test
    void textRoundTrip() {
        Message decoded = codec.decode(codec.encode(message("héllo ✨", EnvelopeCodec.TEXT)));
        assertEquals("héllo ✨", decoded.payload());
    }

    @Test
    void binaryRoundTrip() {
        byte[] payload = new byte[]{0, 1, 2, (byte) 0xff, 42};
        Message decoded = codec.decode(codec.encode(message(payload, EnvelopeCodec.BINARY)));
        assertArrayEquals(payload, (byte[]) decoded.payload());
    }

    @Test
    void nullJsonPayloadSurvives() {
        Message decoded = codec.decode(codec.encode(message(null, EnvelopeCodec.JSON)));
        assertNull(decoded.payload());
    }

    @Test
    void unknownVersionIsRejected() {
        String json = "{\"v\":2,\"id\":\"x\",\"sender\":\"a\",\"recipient\":\"b\","
                + "\"timestamp\":1,\"content_type\":\"text/plain\",\"payload\":\"x\"}";
        BrokerException.EnvelopeException error = assertThrows(
                BrokerException.EnvelopeException.class,
                () -> codec.decode(json.getBytes(StandardCharsets.UTF_8)));
        assertTrue(error.getMessage().contains("version"));
    }

    @Test
    void missingFieldIsRejected() {
        String json = "{\"v\":1,\"id\":\"x\",\"recipient\":\"b\","
                + "\"timestamp\":1,\"content_type\":\"text/plain\",\"payload\":\"x\"}";
        assertThrows(BrokerException.EnvelopeException.class,
                () -> codec.decode(json.getBytes(StandardCharsets.UTF_8)));
    }

    @Test
    void unknownContentTypeIsRejected() {
        String json = "{\"v\":1,\"id\":\"x\",\"sender\":\"a\",\"recipient\":\"b\","
                + "\"timestamp\":1,\"content_type\":\"application/xml\",\"payload\":\"x\"}";
        assertThrows(BrokerException.EnvelopeException.class,
                () -> codec.decode(json.getBytes(StandardCharsets.UTF_8)));
    }

    @Test
    void contentTypesAreInferredFromPayload() {
        assertEquals(EnvelopeCodec.BINARY, EnvelopeCodec.inferContentType(new byte[]{1}));
        assertEquals(EnvelopeCodec.TEXT, EnvelopeCodec.inferContentType("text"));
        assertEquals(EnvelopeCodec.JSON, EnvelopeCodec.inferContentType(Map.of("a", 1)));
        assertEquals(EnvelopeCodec.JSON, EnvelopeCodec.inferContentType(null));
    }
}
