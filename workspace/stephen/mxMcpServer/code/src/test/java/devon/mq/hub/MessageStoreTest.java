package devon.mq.hub;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.postgresql.ds.PGSimpleDataSource;
import java.util.UUID;
import static org.junit.jupiter.api.Assertions.*;

/** Only run against a disposable local cluster with an empty postgres database. */
@EnabledIfEnvironmentVariable(named="MQ_UNIT_PG_PORT",matches="[0-9]+")
class MessageStoreTest {
    @Test void reincarnationAndMonotonicCursor() throws Exception {
        var db = new PGSimpleDataSource();
        db.setURL("jdbc:postgresql://127.0.0.1:"+System.getenv("MQ_UNIT_PG_PORT")+"/postgres");
        db.setUser("python");
        db.setPassword(System.getenv("MQ_UNIT_PG_PASS"));
        try (var c=db.getConnection(); var stmt=c.createStatement()) {
            assertFalse(stmt.executeQuery("select 1 from pg_namespace where nspname='mq_hub'").next());
            var store = new MessageStore(db,new InboxEvents());
            new MessageStore(db,new InboxEvents());
            UUID a=UUID.randomUUID(), b=UUID.randomUUID(), next=UUID.randomUUID();
            stmt.execute("INSERT INTO mq_hub.participant(name,incarnation) VALUES ('alpha','"+a+"'),('beta','"+b+"')");
            var body=MessageStore.JSON.createObjectNode().put("text","hello");
            var old=store.enqueue(a,"beta",null,null,null,"same",body,false);
            UUID id=UUID.fromString(old.path("message_id").asText());
            assertEquals(1,store.claim().size());
            store.deliver(id,"beta");
            long cursor=store.read(b,null,0,10,false).path("next_cursor").asLong();
            assertTrue(cursor>0);
            store.markRead(b,id);
            assertEquals("read",store.status(a,id).path("state").asText());
            var reply=store.enqueue(b,null,null,id,null,"reply",body,false);
            store.deliver(UUID.fromString(reply.path("message_id").asText()),"alpha");
            assertEquals("replied",store.status(a,id).path("state").asText());
            var pending=store.enqueue(b,"alpha",null,null,null,"pending",body,false);
            UUID pendingId=UUID.fromString(pending.path("message_id").asText());
            stmt.execute("UPDATE mq_hub.participant SET released_at=now() WHERE name='alpha'");
            stmt.execute("UPDATE mq_hub.message SET expired=true WHERE recipient_incarnation='"+a+"' AND cursor IS NULL");
            store.deliver(pendingId,"alpha");
            assertEquals("expired",store.status(b,pendingId).path("state").asText());
            assertTrue(store.claim().isEmpty());
            stmt.execute("INSERT INTO mq_hub.participant(name,incarnation) VALUES ('alpha','"+next+"')");
            assertTrue(store.read(next,null,0,10,true).path("messages").isEmpty());
            assertThrows(IllegalArgumentException.class,()->store.status(next,id));
            assertThrows(IllegalArgumentException.class,()->store.enqueue(b,null,null,id,null,"late",body,false));
            var fresh=store.enqueue(next,"beta",null,null,null,"same",body,false);
            UUID freshId=UUID.fromString(fresh.path("message_id").asText());
            assertNotEquals(id,freshId);
            store.deliver(freshId,"beta");
            assertTrue(store.read(b,null,cursor,10,false).path("next_cursor").asLong()>cursor);
        }
    }
}
