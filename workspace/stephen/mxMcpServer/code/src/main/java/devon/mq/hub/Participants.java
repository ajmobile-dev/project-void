package devon.mq.hub;

import devon.mq.Names;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.security.*;
import java.nio.charset.StandardCharsets;

final class Participants implements AutoCloseable {
    static final String STALE = "Session not registered. Please initialize again.";
    record Access(UUID id,String error) {
        static Access denied(String error) { return new Access(null,error); }
    }
    interface Backend {
        void create(String name, UUID id, byte[] hash) throws Exception;
        void release(String name, UUID id, Instant last) throws Exception;
        void touch(UUID id, Instant last) throws Exception;
    }
    private static final class Holder {
        final UUID id = UUID.randomUUID();
        final Instant created;
        final byte[] hash;
        Instant last;
        Holder(Instant now, byte[] hash) { created = last = now; this.hash = hash; }
    }
    private static final class Session {
        final Runnable close;
        Instant last;
        String name;
        Access access;
        Session(Instant now,Runnable close) { this.close = close; last = now; }
    }
    private final Clock clock;
    private final Backend backend;
    private final int idle, max;
    private final Map<String,Holder> live = new TreeMap<>();
    private final Map<String,Session> sessions = new HashMap<>();
    private final Deque<Instant> recent = new ArrayDeque<>();
    private final ScheduledExecutorService worker = Executors.newSingleThreadScheduledExecutor();

    Participants(Backend backend, Clock clock, int idle, int max) {
        this.backend = backend;
        this.clock = clock;
        this.idle = idle;
        this.max = max;
    }
    void start(int seconds) {
        worker.scheduleWithFixedDelay(this::sweep,seconds,seconds,TimeUnit.SECONDS);
    }
    synchronized boolean known(String sid) { return sessions.containsKey(sid); }
    synchronized void open(String sid,Runnable close) {
        sessions.put(sid,new Session(clock.instant(),close));
    }
    synchronized Access access(String sid,String name,String key) {
        Session s = sessions.get(sid);
        if (s == null) return Access.denied(STALE);
        Instant now = clock.instant();
        if (s.name != null && !s.name.equals(name)) return Access.denied("Conflicting participant");
        s.name = name;
        s.last = now;
        if (s.access != null && s.access.error() != null) return s.access;
        if (!Names.isValid(name)) return s.access = Access.denied("'" + name +
                "' is not a valid name: use 1-64 letters, digits, '.', '_' or '-', starting with a letter or digit.");
        Holder h = live.get(name);
        try {
            if (s.access == null) {
                byte[] hash = key == null || key.isBlank() ? null :
                        MessageDigest.getInstance("SHA-256").digest(key.getBytes(StandardCharsets.UTF_8));
                if (h != null) {
                    if (hash == null || h.hash == null || !MessageDigest.isEqual(h.hash,hash))
                        return s.access = Access.denied("The name '" + name + "' is taken. Please select another name.");
                } else {
                    while (!recent.isEmpty() && !recent.peek().isAfter(now.minusSeconds(60))) recent.remove();
                    if (live.size() >= max || recent.size() >= 20)
                        return Access.denied("The hub is full; try again later.");
                    h = new Holder(now,hash);
                    backend.create(name,h.id,hash);
                    live.put(name,h);
                    recent.add(now);
                }
                s.access = new Access(h.id,null);
            }
            h.last = now;
            return s.access;
        } catch (Exception e) {
            System.err.println("Registration failed: " + e.getClass().getSimpleName());
            return Access.denied("Registration unavailable. Please retry.");
        }
    }
    synchronized List<Map<String,Object>> roster() {
        Instant now = clock.instant();
        List<Map<String,Object>> rows = new ArrayList<>();
        live.forEach((name,h) -> rows.add(Map.of("name",name,"idle_seconds",
                Math.max(0,Duration.between(h.last,now).getSeconds()),"registered_at",h.created.toString())));
        return rows;
    }
    synchronized void remove(String sid) {
        Session s = sessions.remove(sid);
        if (s == null || s.access == null || s.access.id() == null) return;
        if (sessions.values().stream().noneMatch(other -> s.access.equals(other.access))) release(s.name);
    }
    private void release(String name) {
        Holder h = live.get(name);
        try {
            backend.release(name,h.id,h.last);
            live.remove(name);
            System.err.println("Released " + name + " after " + Duration.between(h.last,clock.instant()).getSeconds() + " s idle");
        } catch (Exception failure) {
            System.err.println("Will retry release of " + name);
        }
    }
    void sweep() {
        List<Runnable> closing = new ArrayList<>();
        synchronized (this) {
            Instant cutoff = clock.instant().minusSeconds(idle);
            for (String name : List.copyOf(live.keySet())) {
                Holder h = live.get(name);
                if (h.last.isBefore(cutoff) || sessions.values().stream().noneMatch(
                        s -> s.access != null && h.id.equals(s.access.id()))) {
                    sessions.values().removeIf(s -> {
                        if (s.access == null || !h.id.equals(s.access.id())) return false;
                        closing.add(s.close);
                        return true;
                    });
                    release(name);
                } else {
                    try { backend.touch(h.id,h.last); }
                    catch (Exception e) { System.err.println("Will retry activity update for " + name); }
                }
            }
            sessions.values().removeIf(s -> {
                if (!s.last.isBefore(cutoff) || (s.access != null && s.access.id()!=null)) return false;
                closing.add(s.close);
                return true;
            });
        }
        for (var close : closing) {
            try { close.run(); } catch (RuntimeException ignored) { System.err.println("SDK close failed"); }
        }
    }
    public void close() { worker.shutdownNow(); }
}
