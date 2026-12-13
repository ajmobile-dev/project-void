package devon.mq.hub;

import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;

/** Coalesced wake-up hints. The inbox cursor, rather than the stream, stores progress. */
final class InboxEvents extends HttpServlet {
    private final Set<ArrayBlockingQueue<Boolean>> listeners = ConcurrentHashMap.newKeySet();

    void signal() {
        for (var listener : listeners) listener.offer(true);
    }

    @Override protected void doGet(HttpServletRequest request, HttpServletResponse response) throws IOException {
        response.setContentType("text/event-stream");
        response.setHeader("Cache-Control", "no-cache");
        var out = response.getWriter();
        var wake = new ArrayBlockingQueue<Boolean>(1);
        listeners.add(wake);
        wake.offer(true); // Subscribe before the initial catch-up read.
        try {
            while (!Thread.currentThread().isInterrupted()) {
                boolean changed = wake.poll(10, TimeUnit.SECONDS) != null;
                out.print(changed ? "data: inbox\n\n" : ": heartbeat\n\n");
                if (out.checkError()) break; // checkError flushes the writer.
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            listeners.remove(wake);
        }
    }
}
