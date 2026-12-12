package devon.mq;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class NamesTest {

    @Test
    void acceptsNormalNames() {
        assertEquals("alice", Names.requireValid("alice"));
        assertEquals("worker-1.local", Names.requireValid("worker-1.local"));
        assertEquals("A1", Names.requireValid("A1"));
    }

    @Test
    void rejectsInvalidNames() {
        assertThrows(IllegalArgumentException.class, () -> Names.requireValid(""));
        assertThrows(IllegalArgumentException.class, () -> Names.requireValid("-alice"));
        assertThrows(IllegalArgumentException.class, () -> Names.requireValid("alice smith"));
        assertThrows(IllegalArgumentException.class, () -> Names.requireValid("a".repeat(65)));
        assertThrows(IllegalArgumentException.class, () -> Names.requireValid("amq.reserved"));
        assertThrows(NullPointerException.class, () -> Names.requireValid(null));
    }

    @Test
    void validityCheckDoesNotThrow() {
        assertTrue(Names.isValid("alice"));
        assertFalse(Names.isValid("../etc/passwd"));
        assertFalse(Names.isValid(null));
    }
}
