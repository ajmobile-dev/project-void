package devon.mq.hub;

import io.modelcontextprotocol.server.McpServer;
import io.modelcontextprotocol.server.transport.HttpServletStreamableServerTransportProvider;
import org.eclipse.jetty.server.Server;
import org.junit.jupiter.api.*;
import java.net.*;
import java.net.http.*;
import java.time.*;
import static org.junit.jupiter.api.Assertions.*;

class HubErrorsTest {
    @Test void publicResponses() throws Exception {
        var server = new Server(new InetSocketAddress("127.0.0.1",0));
        var transport = HttpServletStreamableServerTransportProvider.builder().mcpEndpoint("/mcp").build();
        var mcp = McpServer.sync(transport).build();
        try (var participants = new Participants(null,Clock.systemUTC(),10,2)) {
            HubMain.install(server,participants,new InboxEvents(),transport);
            server.start();
            var client = HttpClient.newHttpClient();
            for (String path : new String[]{"/","/register","/.well-known/oauth-authorization-server",
                    "/.well-known/oauth-protected-resource/mcp","/mcp/a/b","/mcp/test"}) {
                for (String method : new String[]{"GET","POST","DELETE"}) {
                    var request=HttpRequest.newBuilder(server.getURI().resolve(path)).timeout(Duration.ofSeconds(4))
                            .method(method,HttpRequest.BodyPublishers.noBody());
                    if (path.equals("/mcp/test")) request.header("Mcp-Session-Id","expired");
                    var res=client.send(request.build(),HttpResponse.BodyHandlers.ofString());
                    assertEquals(404,res.statusCode(),path);
                    assertEquals("Not Found\n",res.body());
                }
            }
            for (String path : new String[]{"/mcp","/mcp/test"}) {
                var req=HttpRequest.newBuilder(server.getURI().resolve(path)).timeout(Duration.ofSeconds(4))
                        .header("Accept","application/json, text/event-stream").header("Content-Type","application/json")
                        .POST(HttpRequest.BodyPublishers.ofString("{bad-input")).build();
                var res=client.send(req,HttpResponse.BodyHandlers.ofString());
                assertTrue(res.statusCode()>=400);
                var json=MessageStore.JSON.readTree(res.body());
                assertTrue(json.path("error").has("code"),res.body());
                assertFalse(res.body().contains("stackTrace"));
                assertFalse(res.body().contains("bad-input"));
                assertEquals("2.0",json.path("jsonrpc").asText());
            }
        } finally {
            server.stop();
            mcp.close();
        }
    }
}
