"""Forward local MCP stdio frames to the Java hub's stateless JSON endpoint."""
import http.client
import json
import os
import sys
from urllib.parse import urlsplit


class ResponseFramingError(ValueError):
    pass


def main():
    url = urlsplit(os.environ.get("MQ_HUB_URL", "http://127.0.0.1:8765/mcp"))
    actor = os.environ["MQ_HUB_PARTICIPANT"]
    if url.scheme == "https":
        transport = http.client.HTTPSConnection
    elif url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}:
        transport = http.client.HTTPConnection
    else:
        raise ValueError("Use HTTPS or a loopback HTTP endpoint")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "X-MX-Participant": actor}
    for line in sys.stdin.buffer:
        request = None
        conn = transport(url.hostname, url.port, timeout=30)
        try:
            request = json.loads(line)
            conn.request("POST", url.path or "/mcp", body=line, headers=headers)
            response = conn.getresponse()
            if response.status == 202:
                continue
            if response.status != 200:
                raise RuntimeError(f"Hub returned HTTP {response.status}")
            media_type = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
            if media_type != "application/json":
                raise ResponseFramingError(f"HTTP 200: expected application/json, received {media_type[:100] or 'no Content-Type'}")
            result = json.load(response)
            if request.get("method") == "initialize" and "result" in result:
                headers["MCP-Protocol-Version"] = result["result"]["protocolVersion"]
        except (OSError, ValueError, RuntimeError, http.client.HTTPException) as error:
            print(str(error), file=sys.stderr)
            if not isinstance(request, dict) or "id" not in request:
                continue
            detail = str(error) if isinstance(error, ResponseFramingError) else "Hub request failed"
            result = {"jsonrpc": "2.0", "id": request["id"], "error": {
                "code": -32603, "message": detail + "; retry sends with the same idempotency key"}}
        finally:
            conn.close()
        print(json.dumps(result, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
