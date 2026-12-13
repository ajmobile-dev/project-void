package devon.mq.hub;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import javax.sql.DataSource;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.UUID;

final class MessageStore {
    static final ObjectMapper JSON = new ObjectMapper();
    private final DataSource db;

    private final InboxEvents signals;

    MessageStore(DataSource db, InboxEvents signals) throws SQLException, IOException {
        this.db = db;
        this.signals = signals;
        try (var resource = Objects.requireNonNull(getClass().getResourceAsStream("schema.sql"));
             var c = db.getConnection(); var stmt = c.createStatement()) {
            c.setAutoCommit(false);
            stmt.execute("SELECT pg_advisory_xact_lock(56721001)");
            stmt.execute(new String(resource.readAllBytes(), StandardCharsets.UTF_8));
            c.commit();
        }
    }

    ObjectNode enqueue(UUID from, String recipient, UUID conversation, UUID replyTo, UUID parent,
                       String key, JsonNode payload, boolean replyRequired) throws SQLException {
        try (var c = db.getConnection()) {
            c.setAutoCommit(false);
            UUID originalSender = null;
            if (replyTo != null || parent != null) {
                try (var q = c.prepareStatement("""
                        SELECT sender, conversation_id, sender_incarnation FROM mq_hub.message
                        WHERE id = ? AND recipient_incarnation = ? AND cursor IS NOT NULL
                        """)) {
                    q.setObject(1, replyTo != null ? replyTo : parent);
                    q.setObject(2, from);
                    try (var row = q.executeQuery()) {
                        if (!row.next()) throw new IllegalArgumentException("Original message is not in your inbox");
                        if (replyTo != null) {
                            recipient = row.getString(1);
                            originalSender = row.getObject(3,UUID.class);
                        }
                        if (conversation != null && !conversation.equals(row.getObject(2, UUID.class)))
                            throw new IllegalArgumentException("Parent belongs to another conversation");
                        conversation = row.getObject(2, UUID.class);
                    }
                }
            }
            // Serialize acceptance per recipient so send_order also represents commit order.
            try (var lock = c.prepareStatement("SELECT pg_advisory_xact_lock(56721003, hashtext(?))")) {
                lock.setString(1, recipient);
                lock.execute();
            }
            // Lock the live rows through commit so release cannot miss an accepted message.
            String sender = null;
            UUID to = null;
            try (var q = c.prepareStatement("""
                    SELECT name, incarnation FROM mq_hub.participant WHERE released_at IS NULL
                    AND (incarnation = ? OR name = ?) ORDER BY name FOR SHARE
                    """)) {
                q.setObject(1,from);
                q.setString(2,recipient);
                try (var rows = q.executeQuery()) {
                    while (rows.next()) {
                        UUID holder = rows.getObject(2,UUID.class);
                        if (holder.equals(from)) sender = rows.getString(1);
                        if (recipient.equals(rows.getString(1))) to = holder;
                    }
                }
            }
            if (sender == null) throw new IllegalArgumentException(Participants.STALE);
            if (to == null || (replyTo != null && !to.equals(originalSender)))
                throw new IllegalArgumentException("No participant named '" + recipient + "' is connected.");
            UUID id = UUID.randomUUID();
            try (var q = c.prepareStatement("""
                    INSERT INTO mq_hub.message(id,sender,recipient,idempotency_key,conversation_id,in_reply_to,payload,parent_id,reply_required,sender_incarnation,recipient_incarnation)
                    VALUES(?,?,?,?,?,?,?::jsonb,?,?,?,?) ON CONFLICT(sender_incarnation,idempotency_key) DO NOTHING
                    """)) {
                q.setObject(1, id);
                q.setString(2, sender);
                q.setString(3, recipient);
                q.setString(4, key);
                q.setObject(5, conversation == null ? id : conversation);
                q.setObject(6, replyTo);
                q.setString(7, payload.toString());
                q.setObject(8, parent);
                q.setBoolean(9, replyRequired);
                q.setObject(10,from);
                q.setObject(11,to);
                q.executeUpdate();
            }
            // A separate READ COMMITTED statement sees the winner of a concurrent retry.
            try (var q = c.prepareStatement("""
                    SELECT id, conversation_id, cursor, expired,
                           recipient = ? AND in_reply_to IS NOT DISTINCT FROM ?::uuid
                           AND conversation_id = coalesce(?::uuid,id) AND payload = ?::jsonb
                           AND parent_id IS NOT DISTINCT FROM ?::uuid AS matches
                    FROM mq_hub.message WHERE sender_incarnation = ? AND idempotency_key = ? AND reply_required = ?
                    """)) {
                q.setString(1, recipient);
                q.setObject(2, replyTo);
                q.setObject(3, conversation);
                q.setString(4, payload.toString());
                q.setObject(5, parent);
                q.setObject(6, from);
                q.setString(7, key);
                q.setBoolean(8, replyRequired);
                try (var row = q.executeQuery()) {
                    if (!row.next() || !row.getBoolean("matches"))
                        throw new IllegalArgumentException("Idempotency key already used for different input");
                    ObjectNode result = JSON.createObjectNode().put("message_id", row.getString("id"))
                            .put("conversation_id", row.getString("conversation_id"))
                            .put("state", row.getBoolean("expired") ? "expired" : row.getObject("cursor") == null ? "accepted" : "delivered");
                    c.commit();
                    return result;
                }
            }
        }
    }

    ObjectNode status(UUID actor, UUID id) throws SQLException {
        try (var c = db.getConnection(); var q = c.prepareStatement("""
                SELECT m.conversation_id, m.cursor, m.expired, m.read_at, m.reply_required, EXISTS(
                    SELECT 1 FROM mq_hub.message r WHERE r.in_reply_to = m.id AND r.cursor IS NOT NULL
                    AND r.sender <> '#hub'
                ) AS replied, EXISTS(
                    SELECT 1 FROM mq_hub.message b WHERE b.in_reply_to = m.id AND b.sender = '#hub'
                ) AS bounced
                FROM mq_hub.message m WHERE m.id = ? AND m.sender_incarnation = ?
                """)) {
            q.setObject(1, id);
            q.setObject(2, actor);
            try (var row = q.executeQuery()) {
                if (!row.next()) throw new IllegalArgumentException("Unknown outgoing message");
                String state = row.getBoolean("expired") ? "expired" : row.getObject("cursor") == null ? "accepted" : "delivered";
                if (row.getTimestamp("read_at") != null) state = "read";
                if (row.getBoolean("replied")) state = "replied";
                else if (row.getBoolean("bounced")) state = "bounced";   // the recipient left; see the #hub notice
                return JSON.createObjectNode().put("message_id", id.toString())
                        .put("conversation_id", row.getString("conversation_id")).put("state", state)
                        .put("reply_required", row.getBoolean("reply_required"));
            }
        }
    }

    record Dispatch(String id, String sender, String recipient) {}

    List<Dispatch> claim() throws SQLException {
        // Claims expire after a crash or an ambiguous publish. Delivery is idempotent.
        try (var c = db.getConnection(); var q = c.prepareStatement("""
                WITH batch AS (
                    SELECT m.id FROM mq_hub.message m WHERE m.cursor IS NULL AND NOT m.expired AND m.recipient_incarnation IS NOT NULL AND m.next_attempt <= now()
                    AND NOT EXISTS (
                        SELECT 1 FROM mq_hub.message older WHERE older.recipient_incarnation = m.recipient_incarnation AND NOT older.expired
                        AND older.cursor IS NULL AND older.send_order < m.send_order
                    )
                    ORDER BY m.next_attempt, m.send_order LIMIT 32 FOR UPDATE OF m SKIP LOCKED
                )
                UPDATE mq_hub.message m SET next_attempt = now() + interval '5 seconds'
                FROM batch WHERE m.id = batch.id RETURNING m.id, m.sender, m.recipient
                """); var rows = q.executeQuery()) {
            List<Dispatch> result = new ArrayList<>();
            while (rows.next()) result.add(new Dispatch(rows.getString(1), rows.getString(2), rows.getString(3)));
            return result;
        }
    }

    void deliver(UUID id, String recipient) throws SQLException {
        try (var c = db.getConnection()) {
            c.setAutoCommit(false);
            // Align cursor order with commit order across inbox AND conversation readers.
            // Without serialization a reader could advance past an uncommitted smaller cursor.
            try (var lock = c.createStatement()) {
                lock.execute("SELECT pg_advisory_xact_lock(56721002)");
            }
            boolean changed;
            try (var q = c.prepareStatement("""
                    UPDATE mq_hub.message SET delivered_at = clock_timestamp(),
                    cursor = nextval('mq_hub.delivery_cursor')
                    WHERE id = ? AND recipient = ? AND cursor IS NULL AND NOT expired AND recipient_incarnation IS NOT NULL
                    """)) {
                q.setObject(1, id);
                q.setString(2, recipient);
                changed = q.executeUpdate() == 1;
            }
            c.commit();
            if (changed) signals.signal();
        }
    }

    ObjectNode markRead(UUID actor, UUID id) throws SQLException {
        try (var c = db.getConnection(); var q = c.prepareStatement("""
                UPDATE mq_hub.message SET read_at = coalesce(read_at, clock_timestamp())
                WHERE id = ? AND recipient_incarnation = ? AND cursor IS NOT NULL RETURNING read_at
                """)) {
            q.setObject(1, id);
            q.setObject(2, actor);
            try (var row = q.executeQuery()) {
                if (!row.next()) throw new IllegalArgumentException("Message is not in your inbox");
                return JSON.createObjectNode().put("message_id", id.toString())
                        .put("read_at", row.getTimestamp(1).toInstant().toString());
            }
        }
    }

    ObjectNode read(UUID actor, UUID conversation, long cursor, int limit, boolean history) throws SQLException, IOException {
        String visibility = history ? "(sender_incarnation = ? OR recipient_incarnation = ?)" : "recipient_incarnation = ?";
        String sql = """
                SELECT id, sender, recipient, conversation_id, in_reply_to, parent_id, accepted_at, delivered_at, cursor, payload, reply_required
                FROM mq_hub.message WHERE cursor > ?
                """ + " AND " + visibility
                + (conversation == null ? "" : " AND conversation_id = ?") + " ORDER BY cursor LIMIT ?";
        try (var c = db.getConnection(); var q = c.prepareStatement(sql)) {
            int param = 1;
            q.setLong(param++, cursor);
            q.setObject(param++, actor);
            if (history) q.setObject(param++, actor);
            if (conversation != null) q.setObject(param++, conversation);
            q.setInt(param, limit);
            ArrayNode messages = JSON.createArrayNode();
            try (var rows = q.executeQuery()) {
                while (rows.next()) {
                    var item = messages.addObject();
                    item.put("message_id", rows.getString("id"));
                    for (String field : List.of("sender","recipient","conversation_id","in_reply_to","parent_id"))
                        item.put(field, rows.getString(field));
                    item.put("kind", rows.getString("in_reply_to") == null ? "message" : "reply");
                    for (String field : List.of("accepted_at","delivered_at"))
                        item.put(field, rows.getTimestamp(field).toInstant().toString());
                    item.put("reply_required", rows.getBoolean("reply_required"));
                    item.set("payload", JSON.readTree(rows.getString("payload")));
                    cursor = rows.getLong("cursor");
                    item.put("cursor", cursor);
                }
            }
            ObjectNode result = JSON.createObjectNode().put("next_cursor", cursor);
            result.set("messages", messages);
            return result;
        }
    }
}
