package devon.mq.hub;

import devon.mq.BrokerConfig;
import io.modelcontextprotocol.spec.*;
import reactor.core.publisher.Mono;
import io.modelcontextprotocol.common.McpTransportContext;
import io.modelcontextprotocol.server.McpServer;
import io.modelcontextprotocol.server.transport.HttpServletStreamableServerTransportProvider;
import jakarta.servlet.DispatcherType;
import jakarta.servlet.Filter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.eclipse.jetty.ee10.servlet.FilterHolder;
import org.eclipse.jetty.ee10.servlet.ServletContextHandler;
import org.eclipse.jetty.ee10.servlet.ServletHolder;
import org.eclipse.jetty.server.Server;
import org.postgresql.ds.PGSimpleDataSource;

import java.net.InetSocketAddress;
import java.util.EnumSet;
import java.util.Map;

public final class HubMain {
    public static void main(String[] args) throws Exception {
        if (System.getenv("MQ_HUB_PARTICIPANTS") != null)
            System.err.println("Ignoring obsolete MQ_HUB_PARTICIPANTS");
        var db = new PGSimpleDataSource();
        db.setURL(required("MQ_HUB_JDBC_URL"));
        if (System.getenv("MQ_HUB_DB_USER") != null) db.setUser(System.getenv("MQ_HUB_DB_USER"));
        if (System.getenv("MQ_HUB_DB_PASSWORD") != null) db.setPassword(System.getenv("MQ_HUB_DB_PASSWORD"));
        db.setConnectTimeout(5);
        db.setSocketTimeout(20);
        var signals = new InboxEvents();
        var store = new MessageStore(db, signals);
        // Dedicated topology keeps CLI consumers out of the managed inboxes.
        var broker = BrokerConfig.fromEnvironment()
                .withExchange(System.getenv().getOrDefault("MQ_HUB_EXCHANGE","mq.hub.direct"))
                .withQueuePrefix(System.getenv().getOrDefault("MQ_HUB_QUEUE_PREFIX","mq.hub.inbox."));
        var delivery = new RabbitDelivery(store, broker);
        var participants = new Participants(new Memberships(db, delivery), java.time.Clock.systemUTC(),
                positive("MQ_HUB_IDLE_SECONDS",600), positive("MQ_HUB_MAX_PARTICIPANTS",50));
        var transport = HttpServletStreamableServerTransportProvider.builder().mcpEndpoint("/mcp")
                .maxRequestSize(96 * 1024)
                .contextExtractor(req -> McpTransportContext.create(Map.of("access", req.getAttribute("access")))).build();
        // Only IDs created by the SDK can claim a name.
        var tracked = new McpStreamableServerTransportProvider() {
            public void setSessionFactory(McpStreamableServerSession.Factory factory) {
                transport.setSessionFactory(init -> {
                    var started = factory.startSession(init);
                    var session = started.session();
                    participants.open(session.getId(), () -> session.delete().subscribe());
                    return started;
                });
            }
            public Mono<Void> notifyClients(String method, Object params) {
                return transport.notifyClients(method, params);
            }
            public Mono<Void> closeGracefully() { return transport.closeGracefully(); }
        };
        var spec = McpServer.sync(tracked).serverInfo("mq-conversation-hub","0.1.0");
        new HubTools(store, participants).register(spec);
        var mcp = spec.build();
        int port = Integer.parseInt(System.getenv().getOrDefault("MQ_HUB_PORT","8765"));
        var server = new Server(new InetSocketAddress("127.0.0.1",port));
        var context = new ServletContextHandler();
        context.setContextPath("/");
        Filter identify = (request, response, chain) -> {
            var http = (HttpServletRequest) request;
            var out = (HttpServletResponse) response;
            if (http.getHeader("Origin") != null) {
                out.sendError(403);
                return;
            }
            if (http.getRequestURI().equals("/events")) {
                chain.doFilter(request, response);
                return;
            }
            String actor = http.getHeader("X-MX-Participant");
            String path = http.getRequestURI();
            boolean forward = path.startsWith("/mcp/");
            if (forward) {
                String selected = path.substring(5);
                if (actor != null && !actor.equals(selected)) {
                    out.sendError(400, "Conflicting participant");
                    return;
                }
                actor = selected;
            }
            if (actor == null) {
                out.sendError(400, "Supply X-MX-Participant");
                return;
            }
            String sid = http.getHeader("Mcp-Session-Id");
            String key = http.getHeader("X-MX-Key");
            if (key == null) key = http.getParameter("key");
            boolean deleting = "DELETE".equals(http.getMethod());
            var access = Participants.Access.denied(Participants.STALE);
            if (sid != null && !deleting) {
                access = participants.access(sid,actor,key);
                if (Participants.STALE.equals(access.error())) {
                    stale(http,out);
                    return;
                }
            }
            request.setAttribute("access", access);
            if (forward) request.getRequestDispatcher("/mcp").forward(request,response);
            else chain.doFilter(request,response);
            if (deleting && sid != null && out.getStatus()/100 == 2) participants.remove(sid);
        };
        context.addFilter(new FilterHolder(identify),"/*", EnumSet.of(DispatcherType.REQUEST));
        context.addServlet(new ServletHolder(signals),"/events");
        context.addServlet(new ServletHolder(transport),"/mcp");
        server.setHandler(context);
        server.setStopAtShutdown(true);
        try {
            server.start();
            participants.start(positive("MQ_HUB_SWEEP_SECONDS",60));
            delivery.start();
            server.join();
        } finally {
            participants.close();
            delivery.close();
            mcp.close();
            server.stop();
        }
    }

    // Give callers with a stale session a recoverable tool result even after SDK eviction.
    private static void stale(HttpServletRequest req, HttpServletResponse out) throws java.io.IOException {
        if ("POST".equals(req.getMethod())) {
            byte[] body = req.getInputStream().readNBytes(98305);
            if (body.length > 98304) { out.sendError(413); return; }
            var msg = MessageStore.JSON.readTree(body);
            if (msg != null && msg.hasNonNull("id") && "tools/call".equals(msg.path("method").asText())) {
                out.setContentType("application/json");
                MessageStore.JSON.writeValue(out.getOutputStream(),Map.of("jsonrpc","2.0","id",msg.get("id"),
                    "result",Map.of("isError",true,"content",java.util.List.of(Map.of("type","text","text",Participants.STALE)))));
                return;
            }
        }
        out.sendError(404);
    }

    private static int positive(String name, int fallback) {
        int value = Integer.parseInt(System.getenv().getOrDefault(name,String.valueOf(fallback)));
        if (value < 1) throw new IllegalArgumentException(name + " must be positive");
        return value;
    }

    private static String required(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) throw new IllegalArgumentException("Set " + name);
        return value;
    }
}
