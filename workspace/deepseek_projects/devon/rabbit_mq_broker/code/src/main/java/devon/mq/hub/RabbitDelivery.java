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
    private final Set<String> actors;
    private final BrokerConfig config;
    private final Map<String,BrokerClient> clients = new HashMap<>();
    private final Map<String,Long> reconnectAfter = new HashMap<>();
    private final ScheduledExecutorService worker = Executors.newSingleThreadScheduledExecutor();

    RabbitDelivery(MessageStore store, Set<String> actors, BrokerConfig config) {
        this.store = store;
        this.actors = actors;
        this.config = config;
    }

    void start() {
        worker.scheduleWithFixedDelay(this::dispatch, 0, 300, TimeUnit.MILLISECONDS);
    }

    private synchronized void dispatch() {
        try {
            for (String actor : actors) ensureConsumer(actor);
            for (var message : store.claim()) {
                var sender = clients.get(message.sender());
                if (sender == null || !clients.containsKey(message.recipient())) continue;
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

    private void ensureConsumer(String actor) {
        var current = clients.get(actor);
        if (current != null && current.isConsuming()) return;
        long now = System.nanoTime();
        Long retryAt = reconnectAfter.get(actor);
        if (retryAt != null && now - retryAt < 0) return;
        if (current != null) clients.remove(actor).close();
        var client = new BrokerClient(actor, config);
        client.onType(TYPE, msg -> {
            if (actor.equals(msg.recipient()) && msg.payload() instanceof String id)
                store.deliver(UUID.fromString(id), msg.sender(), actor);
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
