package devon.mq.hub;

import com.fasterxml.jackson.core.type.TypeReference;
import devon.mq.BrokerConfig;
import devon.mq.Names;
import io.modelcontextprotocol.common.McpTransportContext;
import io.modelcontextprotocol.server.McpServer;
import io.modelcontextprotocol.server.transport.HttpServletStatelessServerTransport;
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
import java.nio.file.Path;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.Map;

public final class HubMain {
    public static void main(String[] args) throws Exception {
        var tokenFile = Path.of(required("MQ_HUB_TOKENS_FILE"));
        Map<String,String> credentials = MessageStore.JSON.readValue(tokenFile.toFile(), new TypeReference<>() {});
        Map<String,String> tokens = new HashMap<>();
        credentials.forEach((name, token) -> {
            Names.requireValid(name);
            if (token == null || !token.matches("[A-Za-z0-9_-]{32,256}") || tokens.put(token, name) != null)
                throw new IllegalArgumentException("Participant tokens must be distinct URL-safe secrets of 32–256 characters");
        });
        if (tokens.isEmpty()) throw new IllegalArgumentException("Configure at least one participant");
        var db = new PGSimpleDataSource();
        db.setURL(required("MQ_HUB_JDBC_URL"));
        if (System.getenv("MQ_HUB_DB_USER") != null) db.setUser(System.getenv("MQ_HUB_DB_USER"));
        if (System.getenv("MQ_HUB_DB_PASSWORD") != null) db.setPassword(System.getenv("MQ_HUB_DB_PASSWORD"));
        db.setConnectTimeout(5);
        db.setSocketTimeout(20);
        var store = new MessageStore(db);
        // Dedicated topology keeps CLI consumers out of the managed inboxes.
        var broker = BrokerConfig.fromEnvironment()
                .withExchange(System.getenv().getOrDefault("MQ_HUB_EXCHANGE","mq.hub.direct"))
                .withQueuePrefix(System.getenv().getOrDefault("MQ_HUB_QUEUE_PREFIX","mq.hub.inbox."));
        var delivery = new RabbitDelivery(store, credentials.keySet(), broker);
        var transport = HttpServletStatelessServerTransport.builder().messageEndpoint("/mcp")
                .maxRequestSize(96 * 1024)
                .contextExtractor(req -> McpTransportContext.create(Map.of("actor", req.getAttribute("actor")))).build();
        var spec = McpServer.sync(transport).serverInfo("mq-conversation-hub","0.1.0");
        new HubTools(store, credentials.keySet()).register(spec);
        var mcp = spec.build();
        int port = Integer.parseInt(System.getenv().getOrDefault("MQ_HUB_PORT","8765"));
        var server = new Server(new InetSocketAddress("127.0.0.1",port));
        var context = new ServletContextHandler();
        context.setContextPath("/");
        Filter authenticate = (request, response, chain) -> {
            var http = (HttpServletRequest) request;
            var out = (HttpServletResponse) response;
            if (http.getHeader("Origin") != null) {
                out.sendError(403);
                return;
            }
            String auth = http.getHeader("Authorization");
            String actor = auth != null && auth.startsWith("Bearer ") ? tokens.get(auth.substring(7)) : null;
            if (actor == null) {
                out.setHeader("WWW-Authenticate","Bearer");
                out.sendError(401);
                return;
            }
            request.setAttribute("actor",actor);
            chain.doFilter(request,response);
        };
        context.addFilter(new FilterHolder(authenticate),"/*", EnumSet.of(DispatcherType.REQUEST));
        context.addServlet(new ServletHolder(transport),"/mcp");
        server.setHandler(context);
        server.setStopAtShutdown(true);
        try {
            server.start();
            delivery.start();
            server.join();
        } finally {
            delivery.close();
            mcp.close();
            server.stop();
        }
    }

    private static String required(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) throw new IllegalArgumentException("Set " + name);
        return value;
    }
}
