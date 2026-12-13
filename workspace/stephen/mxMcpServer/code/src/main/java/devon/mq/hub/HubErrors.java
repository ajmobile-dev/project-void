package devon.mq.hub;

import org.eclipse.jetty.http.HttpHeader;
import org.eclipse.jetty.server.Handler;
import org.eclipse.jetty.server.Request;
import org.eclipse.jetty.server.Response;
import org.eclipse.jetty.util.Callback;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;

/** Normalize SDK exception serialization and servlet error pages at the HTTP boundary.
 * Successful JSON-RPC replies and long-lived SSE streams pass through unchanged. */
final class HubErrors extends Handler.Wrapper {
    HubErrors(Handler delegate) { super(delegate); }

    @Override public boolean handle(Request req, Response res, Callback done) throws Exception {
        return super.handle(req, new Response.Wrapper(req,res) {
            private boolean replaced;

            @Override public void write(boolean last, ByteBuffer data, Callback callback) {
                int status = getStatus();
                if (status < 400) {
                    super.write(last,data,callback);
                    return;
                }
                if (data != null) data.position(data.limit());
                if (replaced) {
                    super.write(last,null,callback);
                    return;
                }
                replaced = true;
                boolean missing = status == 404;
                String message = switch (status) {
                    case 403 -> "Forbidden";
                    case 405 -> "Method not allowed";
                    case 406 -> "Not acceptable";
                    case 413 -> "Request too large";
                    case 415 -> "Unsupported media type";
                    default -> status >= 500 ? "Internal error" : "Invalid request";
                };
                int code = status >= 500 ? -32603 : -32600;
                String body = missing ? "Not Found\n" :
                        "{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":" + code +
                        ",\"message\":\"" + message + "\"}}";
                byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
                var headers = getHeaders();
                headers.remove(HttpHeader.CONTENT_LENGTH);
                headers.remove(HttpHeader.CONTENT_ENCODING);
                headers.put(HttpHeader.CONTENT_TYPE,missing ? "text/plain; charset=utf-8" : "application/json");
                headers.put(HttpHeader.CACHE_CONTROL,"no-store");
                super.write(last,ByteBuffer.wrap(bytes),callback);
            }
        },done);
    }
}
