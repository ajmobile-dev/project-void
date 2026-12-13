package devon.mq;

import org.junit.jupiter.api.Test;

import java.time.Duration;

import static org.junit.jupiter.api.Assertions.*;

class BrokerConfigTest {

    @Test
    void defaultsAreSane() {
        BrokerConfig config = BrokerConfig.defaults();
        assertEquals(BrokerConfig.DEFAULT_URL, config.url());
        assertEquals("mq.inbox.alice", config.queueFor("alice"));
        assertEquals(32, config.prefetch());
    }

    @Test
    void rejectsInvalidSettings() {
        assertThrows(IllegalArgumentException.class, () -> BrokerConfig.defaults().withUrl("http://localhost"));
        assertThrows(IllegalArgumentException.class, () -> BrokerConfig.defaults().withExchange("amq.direct"));
        assertThrows(IllegalArgumentException.class, () -> BrokerConfig.defaults().withPrefetch(0));
        assertThrows(IllegalArgumentException.class, () -> BrokerConfig.defaults().withMaxMessageBytes(0));
        assertThrows(IllegalArgumentException.class,
                () -> BrokerConfig.defaults().withConfirmTimeout(Duration.ZERO));
    }

    @Test
    void withMethodsReturnNewInstances() {
        BrokerConfig base = BrokerConfig.defaults();
        BrokerConfig changed = base.withQueuePrefix("custom.").withPrefetch(5);
        assertEquals("mq.inbox.", base.queuePrefix());
        assertEquals("custom.", changed.queuePrefix());
        assertEquals(5, changed.prefetch());
        assertNotSame(base, changed);
    }

    @Test
    void queueNamingRejectsBadNames() {
        assertThrows(IllegalArgumentException.class, () -> BrokerConfig.defaults().queueFor("bad name"));
    }
}
