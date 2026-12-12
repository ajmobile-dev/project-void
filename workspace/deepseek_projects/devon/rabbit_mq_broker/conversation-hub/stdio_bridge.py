"""Forward local MCP stdio frames to the Java hub's stateless JSON endpoint."""
import http.client
import json
import os
import sys
from urllib.parse import urlsplit


def main():
    url = urlsplit(os.environ.get("MQ_HUB_URL", "http://127.0.0.1:8765/mcp"))
    token = os.environ["MQ_HUB_TOKEN"]
    if url.scheme == "https":
        transport = http.client.HTTPSConnection
    elif url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}:
        transport = http.client.HTTPConnection
    else:
        raise ValueError("Use HTTPS or a loopback HTTP endpoint")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Authorization": "Bearer " + token}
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
            result = json.load(response)
            if request.get("method") == "initialize" and "result" in result:
                headers["MCP-Protocol-Version"] = result["result"]["protocolVersion"]
        except (OSError, ValueError, RuntimeError, http.client.HTTPException) as error:
            print(str(error), file=sys.stderr)
            if not isinstance(request, dict) or "id" not in request:
                continue
            result = {"jsonrpc": "2.0", "id": request["id"], "error": {
                "code": -32603, "message": "Hub request failed; retry sends with the same idempotency key"}}
        finally:
            conn.close()
        print(json.dumps(result, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
