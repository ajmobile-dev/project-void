package devon.mq.hub;

import javax.sql.DataSource;
import java.sql.*;
import java.time.Instant;
import java.util.UUID;

/** SDK session IDs stay in memory. Only the holder and digest survive in PostgreSQL. */
final class Memberships implements Participants.Backend {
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
             var expire = c.prepareStatement(
                "UPDATE mq_hub.message SET expired=true WHERE recipient_incarnation=? AND cursor IS NULL")) {
            c.setAutoCommit(false);
            end.setTimestamp(1,Timestamp.from(last));
            end.setObject(2,id);
            end.executeUpdate();
            expire.setObject(1,id);
            expire.executeUpdate();
            c.commit();
        }
        delivery.dropConsumer(name);
    }
}
