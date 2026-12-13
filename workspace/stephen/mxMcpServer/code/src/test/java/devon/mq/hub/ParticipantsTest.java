package devon.mq.hub;

import org.junit.jupiter.api.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

class ParticipantsTest {
    private Instant now = Instant.EPOCH;
    private final Clock clock = new Clock() {
        public ZoneId getZone() { return ZoneOffset.UTC; }
        public Clock withZone(ZoneId zone) { return this; }
        public Instant instant() { return now; }
    };
    private final List<UUID> released = new ArrayList<>();
    private final AtomicInteger closed = new AtomicInteger();
    private final Participants registry = new Participants(new Participants.Backend() {
        public void create(String name,UUID id,byte[] hash) {
            if (hash != null) assertEquals(32,hash.length);
        }
        public void release(String name,UUID id,Instant last) { released.add(id); }
        public void touch(UUID id,Instant last) {}
    },clock,5,50);

    @BeforeEach void open() {
        for (String sid : List.of("one","two","three")) registry.open(sid,closed::incrementAndGet);
    }
    @AfterEach void close() { registry.close(); }

    @Test void registrationRace() throws Exception {
        var pool = Executors.newFixedThreadPool(2);
        var gate = new CyclicBarrier(2);
        try {
            var a = pool.submit(() -> { gate.await(); return registry.access("one","test",null); });
            var b = pool.submit(() -> { gate.await(); return registry.access("two","test",null); });
            var results = List.of(a.get(5,TimeUnit.SECONDS),b.get(5,TimeUnit.SECONDS));
            assertEquals(1,results.stream().filter(r -> r.id()!=null).count());
            assertEquals(1,results.stream().filter(r -> "The name 'test' is taken. Please select another name.".equals(r.error())).count());
        } finally { pool.shutdownNow(); }
    }
    @Test void sharedOwnerAndLastDelete() {
        var a = registry.access("one","test","shared");
        assertNotNull(a.id());
        assertEquals(a,registry.access("two","test","shared"));
        assertNull(registry.access("three","test","wrong").id());
        registry.remove("one");
        assertTrue(released.isEmpty());
        registry.remove("two");
        assertEquals(List.of(a.id()),released);
        assertTrue(registry.roster().isEmpty());
    }
    @Test void staleSessionCannotReacquire() {
        var first = registry.access("one","test",null);
        now = now.plusSeconds(5);
        registry.sweep();
        assertTrue(released.isEmpty());
        now = now.plusSeconds(1);
        registry.sweep();
        assertEquals(List.of(first.id()),released);
        assertEquals(3,closed.get());
        assertEquals(Participants.STALE,registry.access("one","test",null).error());
        registry.open("fresh",()->{});
        assertNotEquals(first.id(),registry.access("fresh","test",null).id());
    }
    @Test void activityIsShared() {
        var a = registry.access("one","test","k");
        registry.access("two","test","k");
        now = now.plusSeconds(4);
        registry.access("two","test",null);
        now = now.plusSeconds(3);
        registry.sweep();
        assertEquals(a,registry.access("one","test",null));
        assertTrue(released.isEmpty());
    }
    @Test void invalidOrSpoofed() {
        assertEquals(Participants.STALE,registry.access("unknown","test",null).error());
        assertEquals("'amq.bad' is not a valid name: use 1-64 letters, digits, '.', '_' or '-', starting with a letter or digit.",
                registry.access("one","amq.bad",null).error());
        registry.access("two","test",null);
        assertNull(registry.access("two","other",null).id());
        assertNull(registry.access("three","test","k").id());
    }
    @Test void rollingLimit() {
        for (int i=0;i<21;i++) {
            registry.open("s"+i,()->{});
            var result = registry.access("s"+i,"n"+i,null);
            if (i<20) assertNotNull(result.id());
            else assertEquals("The hub is full; try again later.",result.error());
        }
    }
}
