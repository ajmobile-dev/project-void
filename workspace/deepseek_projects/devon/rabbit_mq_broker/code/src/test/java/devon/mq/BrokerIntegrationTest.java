package devon.mq;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.Timeout;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.*;

/**
 * End-to-end tests against a real RabbitMQ.
 *
 * <p>If no broker is reachable at {@code MQ_BROKER_URL} (default localhost) the
 * whole class is skipped rather than failed.
 */
@Timeout(30)
class BrokerIntegrationTest {

    private static BrokerConfig config;
    private final List<BrokerClient> clients = new ArrayList<>();

    @BeforeAll
    static void requireBroker() {
        config = BrokerConfig.fromEnvironment();
        BrokerClient probe = new BrokerClient("it.probe." + suffix(), config);
        try {
            probe.open();
        } catch (RuntimeException e) {
            System.err.println("SKIPPING integration tests: RabbitMQ not reachable at "
                    + config.url() + ": " + e);
            Assumptions.assumeTrue(false,
                    "RabbitMQ not reachable at " + config.url() + ": " + e.getMessage());
            return;
        }
        try {
            probe.deleteInbox();
        } catch (RuntimeException ignored) {
            // best effort
        } finally {
            probe.close();
        }
    }

    @AfterEach
    void cleanup() {
        for (BrokerClient client : clients) {
            try {
                client.deleteInbox();
            } catch (RuntimeException ignored) {
                // the connection may already be gone
            }
            client.close();
        }
        clients.clear();
    }

    @Test
    void sendAndReceiveJson() throws Exception {
        BrokerClient alice = newClient("alice");
        BrokerClient bob = newClient("bob");

        CountDownLatch delivered = new CountDownLatch(1);
        AtomicReference<Message> box = new AtomicReference<>();
        alice.onMessage(message -> {
            box.set(message);
            delivered.countDown();
        });

        bob.send(alice.name(), Map.of("hello", "world", "n", 7),
                BrokerClient.SendOptions.defaults().withType("greeting"));

        assertTrue(delivered.await(5, TimeUnit.SECONDS), "message was not delivered");
        Message message = box.get();
        assertNotNull(message);
        assertEquals(bob.name(), message.sender());
        assertEquals(alice.name(), message.recipient());
        assertEquals("greeting", message.type());
        assertEquals(bob.name(), message.replyTo());
        assertInstanceOf(Map.class, message.payload());
        assertEquals("world", ((Map<?, ?>) message.payload()).get("hello"));
        assertEquals(7, ((Number) ((Map<?, ?>) message.payload()).get("n")).intValue());
    }

    @Test
    void replyCompletesRequest() throws Exception {
        BrokerClient alice = newClient("alice");
        BrokerClient bob = newClient("bob");

        alice.onMessage(message -> alice.reply(message, Map.of("pong", true)));

        Message reply = bob.request(alice.name(), "ping", Duration.ofSeconds(5));

        assertEquals(alice.name(), reply.sender());
        assertEquals(bob.name(), reply.recipient());
        assertNotNull(reply.correlationId(), "a reply must preserve the correlation id");
        assertEquals(true, ((Map<?, ?>) reply.payload()).get("pong"));
    }

    @Test
    void binaryPayloadRoundTrip() throws Exception {
        BrokerClient alice = newClient("alice");
        BrokerClient bob = newClient("bob");

        byte[] payload = new byte[256];
        for (int i = 0; i < payload.length; i++) {
            payload[i] = (byte) i;
        }

        CountDownLatch delivered = new CountDownLatch(1);
        AtomicReference<Object> box = new AtomicReference<>();
        alice.onMessage(message -> {
            box.set(message.payload());
            delivered.countDown();
        });

        bob.send(alice.name(), payload);

        assertTrue(delivered.await(5, TimeUnit.SECONDS), "binary message was not delivered");
        assertArrayEquals(payload, (byte[]) box.get());
    }

    @Test
    void unknownRecipientIsReported() {
        BrokerClient bob = newClient("bob");
        String missing = "it.nobody." + suffix();

        assertThrows(BrokerException.RecipientNotFound.class, () ->
                bob.send(missing, "x",
                        BrokerClient.SendOptions.defaults().requireRecipient(true)));
    }

    @Test
    void requestTimesOutWhenNobodyReplies() {
        BrokerClient bob = newClient("bob");
        BrokerClient quiet = newClient("quiet");
        quiet.onMessage(message -> {
            // deliberately does not reply
        });

        assertThrows(BrokerException.RequestTimeout.class, () ->
                bob.request(quiet.name(), "x", Duration.ofMillis(500)));
    }

    @Test
    void preservesPerInboxOrder() throws Exception {
        BrokerClient alice = newClient("alice");
        BrokerClient bob = newClient("bob");

        int count = 20;
        List<String> seen = Collections.synchronizedList(new ArrayList<>());
        CountDownLatch delivered = new CountDownLatch(count);
        alice.onMessage(message -> {
            seen.add((String) message.payload());
            delivered.countDown();
        });

        for (int i = 0; i < count; i++) {
            bob.send(alice.name(), "m-" + i);
        }

        assertTrue(delivered.await(10, TimeUnit.SECONDS), "not all messages arrived");
        assertEquals(IntStream.range(0, count).mapToObj(i -> "m-" + i).toList(), seen);
    }

    @Test
    void oversizedMessagesAreRejectedLocally() {
        BrokerConfig tiny = config.withMaxMessageBytes(64);
        BrokerClient client = newClient("small", tiny);

        assertThrows(BrokerException.MessageTooLarge.class, () ->
                client.send("it.nobody", "x".repeat(500)));
    }

    private BrokerClient newClient(String role) {
        return newClient(role, config);
    }

    private BrokerClient newClient(String role, BrokerConfig cfg) {
        BrokerClient client = new BrokerClient("it." + role + "." + suffix(), cfg);
        client.open();
        clients.add(client);
        return client;
    }

    private static String suffix() {
        return UUID.randomUUID().toString().substring(0, 8);
    }
}
