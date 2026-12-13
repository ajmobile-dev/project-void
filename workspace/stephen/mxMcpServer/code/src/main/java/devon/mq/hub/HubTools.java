package devon.mq.hub;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import devon.mq.Names;
import io.modelcontextprotocol.json.McpJsonDefaults;
import io.modelcontextprotocol.server.McpServer;
import io.modelcontextprotocol.spec.McpSchema;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

import java.util.UUID;

import static devon.mq.hub.MessageStore.JSON;

final class HubTools {
    private static final Logger LOG = LoggerFactory.getLogger(HubTools.class);
    private static final Map<String, Object> UUID_FIELD = Map.of("type","string","format","uuid");
    private static final Map<String, Object> KEY = Map.of("type","string","minLength",1,"maxLength",128);
    private static final Map<String, Object> READ = Map.of(
            "cursor", Map.of("type","integer","minimum",0),
            "limit", Map.of("type","integer","minimum",1,"maximum",25),
            "conversation_id", UUID_FIELD);
    private final MessageStore store;
    private final Participants actors;

    HubTools(MessageStore store, Participants actors) {
        this.store = store;
        this.actors = actors;
    }

    void register(McpServer.SyncSpecification<?> server) {
        register(server, "send", "Queue a JSON payload for a named participant. Reuse the same idempotency_key on retries.",
                Map.of("recipient",Map.of("type","string"),"conversation_id",UUID_FIELD,"parent_id",UUID_FIELD,"reply_required",Map.of("type","boolean"),
                        "payload",Map.of(),"idempotency_key",KEY), List.of("recipient","payload","idempotency_key"));
        register(server, "reply", "Reply to a delivered message. The hub derives the recipient and conversation.",
                Map.of("in_reply_to",UUID_FIELD,"payload",Map.of(),"idempotency_key",KEY),
                List.of("in_reply_to","payload","idempotency_key"));
        register(server, "receive", "Read your inbox after a cursor. Save next_cursor after processing the page.",
                READ, List.of());
        register(server, "mark_read", "Acknowledge handing a delivered message to a model turn.",
                Map.of("message_id", UUID_FIELD), List.of("message_id"));
        register(server, "status", "Check an outgoing message: accepted, delivered to its durable inbox, or replied.",
                Map.of("message_id",UUID_FIELD), List.of("message_id"));
        register(server, "history", "Read delivered conversation messages you sent or received, in cursor order.",
                READ, List.of());
        register(server,"participants","List connected participants and idle times.",Map.of(),List.of());
    }

    private void register(McpServer.SyncSpecification<?> server, String name, String description,
                          Map<String,Object> properties, List<String> required) {
        var schema = Map.of("type","object","properties",properties,"required",required,"additionalProperties",false);
        var tool = McpSchema.Tool.builder().name(name).description(description)
                .inputSchema(McpJsonDefaults.getMapper(), JSON.valueToTree(schema).toString()).build();
        server.toolCall(tool, (ctx, request) -> {
            try {
                var access = (Participants.Access)ctx.transportContext().get("access");
                if (access.error() != null) return error(access.error());
                ObjectNode args = JSON.valueToTree(request.arguments() == null ? Map.of() : request.arguments());
                args.fieldNames().forEachRemaining(k -> {
                    if (!properties.containsKey(k)) throw new IllegalArgumentException("Unexpected argument: " + k);
                });
                for (String k : required) {
                    if (!args.has(k)) throw new IllegalArgumentException("Missing argument: " + k);
                }
                UUID actor = access.id();
                ObjectNode result = execute(actor, name, args);
                return McpSchema.CallToolResult.builder().addTextContent(result.toString())
                        .structuredContent(JSON.convertValue(result, Map.class)).build();
            } catch (IllegalArgumentException e) {
                return error(e.getMessage());
            } catch (Exception e) {
                LOG.warn("Tool {} failed: {}", name, e.getClass().getSimpleName());
                return error("Storage unavailable or payload cannot be stored; retry transient errors with the same key");
            }
        });
    }

    private ObjectNode execute(UUID actor, String name, ObjectNode args) throws Exception {
        if (name.equals("participants")) return JSON.createObjectNode().set("participants",JSON.valueToTree(actors.roster()));
        if (name.equals("mark_read")) return store.markRead(actor, uuid(args, "message_id"));
        if (name.equals("status")) return store.status(actor, uuid(args, "message_id"));
        UUID conversation = uuid(args, "conversation_id");
        if (name.equals("history") || name.equals("receive")) {
            long cursor = integer(args, "cursor", 0, Long.MAX_VALUE, 0);
            int limit = (int) integer(args, "limit", 1, 25, 10);
            return store.read(actor, conversation, cursor, limit, name.equals("history"));
        }
        String key = text(args, "idempotency_key");
        if (key.isBlank() || key.length() > 128) throw new IllegalArgumentException("Invalid idempotency_key");
        JsonNode payload = args.get("payload");
        if (payload.toString().getBytes(StandardCharsets.UTF_8).length > 65536)
            throw new IllegalArgumentException("JSON payload exceeds 65536 bytes");
        if (name.equals("reply"))
            return store.enqueue(actor, null, null, uuid(args, "in_reply_to"), null, key, payload, false);
        String recipient = Names.requireValid(text(args,"recipient"));
        if (args.has("reply_required") && !args.get("reply_required").isBoolean())
            throw new IllegalArgumentException("reply_required must be boolean");
        return store.enqueue(actor, recipient, conversation, null, uuid(args,"parent_id"), key, payload, args.path("reply_required").asBoolean(false));
    }

    private static long integer(ObjectNode args, String key, long min, long max, long fallback) {
        if (!args.has(key)) return fallback;
        JsonNode v = args.get(key);
        if (!v.isIntegralNumber() || !v.canConvertToLong() || v.longValue() < min || v.longValue() > max)
            throw new IllegalArgumentException("Invalid " + key);
        return v.longValue();
    }

    private static UUID uuid(ObjectNode args, String key) {
        if (!args.has(key)) return null;
        String value = text(args, key);
        UUID id = UUID.fromString(value);
        if (!id.toString().equalsIgnoreCase(value)) throw new IllegalArgumentException("Invalid " + key);
        return id;
    }

    private static String text(ObjectNode args, String key) {
        if (!args.path(key).isTextual()) throw new IllegalArgumentException("Expected text for " + key);
        return args.get(key).textValue();
    }

    private static McpSchema.CallToolResult error(String message) {
        return McpSchema.CallToolResult.builder().isError(true).addTextContent(message).build();
    }
}
