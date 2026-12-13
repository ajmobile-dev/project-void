package devon.mq.hub;

import devon.mq.BrokerClient;
import devon.mq.BrokerConfig;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/** Owns the hub's consumers independently of MCP sessions and model turns. */
final class RabbitDelivery implements AutoCloseable {
    private static final Logger LOG = LoggerFactory.getLogger(RabbitDelivery.class);
    private static final String TYPE = "mq.hub.message.v1";
    private final MessageStore store;
    private final Set<String> actors = new java.util.HashSet<>();
    private final Set<String> pendingDelete = new java.util.HashSet<>();
    private final BrokerConfig config;
    private final Map<String,BrokerClient> clients = new HashMap<>();
    private final Map<String,Long> reconnectAfter = new HashMap<>();
    private final ScheduledExecutorService worker = Executors.newSingleThreadScheduledExecutor();

    RabbitDelivery(MessageStore store, BrokerConfig config) {
        this.store = store;
        this.config = config;
    }

    void start() {
        worker.scheduleWithFixedDelay(this::dispatch, 0, 300, TimeUnit.MILLISECONDS);
    }

    private synchronized void dispatch() {
        try {
            for (String name : Set.copyOf(pendingDelete)) dropConsumer(name);
            for (String actor : actors) ensureConsumer(actor);
            for (var message : store.claim()) {
                // Use the recipient connection for the internal wake hint, even after sender disconnects.
                var sender = clients.get(message.recipient());
                if (sender == null) continue;
                try {
                    sender.send(message.recipient(), message.id(),
                            BrokerClient.SendOptions.defaults().withType(TYPE).requireRecipient(true));
                } catch (RuntimeException e) {
                    LOG.warn("Publish for message {} interrupted; its durable row will be retried", message.id());
                }
            }
        } catch (Exception e) {
            LOG.warn("Dispatch interrupted ({}). Pending rows will be retried.", e.getClass().getSimpleName());
            try {
                TimeUnit.SECONDS.sleep(2);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
        }
    }

    synchronized void dropConsumer(String actor) {
        actors.remove(actor);
        reconnectAfter.remove(actor);
        var client = clients.remove(actor);
        try {
            if (client != null && client.isOpen()) client.deleteInbox();
            else {
                var factory = new com.rabbitmq.client.ConnectionFactory();
                factory.setUri(config.url());
                factory.setAutomaticRecoveryEnabled(false);
                factory.setConnectionTimeout((int)config.connectTimeout().toMillis());
                try (var conn = factory.newConnection(); var channel = conn.createChannel()) {
                    channel.queueDelete(config.queueFor(actor));
                }
            }
            pendingDelete.remove(actor);
        } catch (Exception e) {
            pendingDelete.add(actor);
            LOG.warn("Will retry inbox deletion for {}", actor);
        } finally {
            if (client != null) client.close();
        }
    }

    synchronized void ensureConsumer(String actor) {
        pendingDelete.remove(actor);
        actors.add(actor);
        var current = clients.get(actor);
        if (current != null && current.isConsuming()) return;
        long now = System.nanoTime();
        Long retryAt = reconnectAfter.get(actor);
        if (retryAt != null && now - retryAt < 0) return;
        if (current != null) clients.remove(actor).close();
        var client = new BrokerClient(actor, config);
        client.onType(TYPE, msg -> {
            if (actor.equals(msg.sender()) && actor.equals(msg.recipient()) && msg.payload() instanceof String id)
                store.deliver(UUID.fromString(id), actor);
        });
        try {
            client.openExclusive();
            clients.put(actor, client);
            reconnectAfter.remove(actor);
        } catch (RuntimeException e) {
            client.close();
            reconnectAfter.put(actor, System.nanoTime() + TimeUnit.SECONDS.toNanos(5));
            LOG.warn("Inbox {} unavailable; will reconnect ({})", actor, e.getClass().getSimpleName());
        }
    }

    @Override public void close() {
        worker.shutdownNow();
        synchronized (this) {
            clients.values().forEach(BrokerClient::close);
        }
    }
}
