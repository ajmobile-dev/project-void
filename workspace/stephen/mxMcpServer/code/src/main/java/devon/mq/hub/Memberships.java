package devon.mq.hub;

import javax.sql.DataSource;
import java.sql.*;
import java.time.Instant;
import java.util.UUID;

/** SDK session IDs stay in memory. Only the holder and digest survive in PostgreSQL. */
final class Memberships implements Participants.Backend {
    /** The sender of bounce notices. Not a valid participant name, so nobody can register or impersonate it. */
    static final String HUB = "#hub";
    /**
     * When a name is released, every live sender still waiting on it is told at once, instead of waiting for
     * nothing: messages to it that were never delivered, and reply_required messages it never answered.
     * The notice is a reply (in_reply_to = the original message), so a client waiting for the reply wakes.
     */
    private static final String BOUNCE = """
            INSERT INTO mq_hub.message(id,sender,recipient,idempotency_key,conversation_id,in_reply_to,payload,
                                       reply_required,sender_incarnation,recipient_incarnation)
            SELECT gen_random_uuid(), '#hub', m.sender, 'bounce:' || m.id, m.conversation_id, m.id,
                   jsonb_build_object('type','bounce',
                       'reason', CASE WHEN m.cursor IS NULL THEN 'not_delivered' ELSE 'not_answered' END,
                       'recipient', m.recipient, 'message_id', m.id,
                       'text', CASE WHEN m.cursor IS NULL
                           THEN 'Undeliverable: ' || m.recipient || ' disconnected before your message was delivered.'
                           ELSE m.recipient || ' disconnected without replying to your message.' END),
                   false, NULL, m.sender_incarnation
            FROM mq_hub.message m
            JOIN mq_hub.participant s ON s.incarnation = m.sender_incarnation AND s.released_at IS NULL
            WHERE m.recipient_incarnation = ? AND NOT m.expired
              AND m.sender_incarnation IS DISTINCT FROM m.recipient_incarnation
              AND (m.cursor IS NULL OR (m.reply_required AND NOT EXISTS (
                       SELECT 1 FROM mq_hub.message r WHERE r.in_reply_to = m.id AND r.sender_incarnation = m.recipient_incarnation)))
              AND NOT EXISTS (SELECT 1 FROM mq_hub.message b WHERE b.in_reply_to = m.id AND b.sender = '#hub')
            """;
    private final DataSource db;
    private final RabbitDelivery delivery;

    Memberships(DataSource db, RabbitDelivery delivery) throws SQLException {
        this.db = db;
        this.delivery = delivery;
        try (var c = db.getConnection(); var q = c.createStatement();
             var rows = q.executeQuery("SELECT name,incarnation,last_seen FROM mq_hub.participant WHERE released_at IS NULL")) {
            while (rows.next()) release(rows.getString(1),rows.getObject(2,UUID.class),rows.getTimestamp(3).toInstant());
        }
    }
    public void create(String name, UUID id, byte[] hash) throws SQLException {
        try (var c = db.getConnection(); var q = c.prepareStatement(
                "INSERT INTO mq_hub.participant(name,incarnation,owner_hash) VALUES(?,?,?)")) {
            q.setString(1,name);
            q.setObject(2,id);
            q.setBytes(3,hash);
            q.executeUpdate();
        }
        delivery.ensureConsumer(name);
    }
    public void touch(UUID id, Instant last) throws SQLException {
        try (var c = db.getConnection(); var q = c.prepareStatement(
                "UPDATE mq_hub.participant SET last_seen=? WHERE incarnation=?")) {
            q.setTimestamp(1,Timestamp.from(last));
            q.setObject(2,id);
            q.executeUpdate();
        }
    }
    public void release(String name, UUID id, Instant last) throws SQLException {
        try (var c = db.getConnection(); var end = c.prepareStatement(
                "UPDATE mq_hub.participant SET last_seen=?, released_at=clock_timestamp() WHERE incarnation=?");
             var bounce = c.prepareStatement(BOUNCE);
             var expire = c.prepareStatement(
                "UPDATE mq_hub.message SET expired=true WHERE recipient_incarnation=? AND cursor IS NULL")) {
            c.setAutoCommit(false);
            end.setTimestamp(1,Timestamp.from(last));
            end.setObject(2,id);
            end.executeUpdate();
            bounce.setObject(1,id);
            int bounced = bounce.executeUpdate();
            expire.setObject(1,id);
            expire.executeUpdate();
            c.commit();
            if (bounced > 0) System.err.println("Bounced " + bounced + " message(s) waiting on " + name);
        }
        delivery.dropConsumer(name);
    }
}
