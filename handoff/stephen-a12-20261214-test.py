"""Run from /python with .venv/bin/python. Only contacts a loopback stub for MCP."""
import json
import os
import select
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

class Hub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = msg["method"]
        assert self.headers["X-MX-Participant"] == "ai-studio"
        assert method in ("initialize", "notifications/initialized", "tools/list")
        self.send_response(200)
        self.send_header("Mcp-Session-Id", "a12-test")
        self.end_headers()
        if method == "tools/list" and mode == "mount-error":
            self.wfile.write(b'{"error":{"code":-32603,"message":"expected test failure"}}')
        else:
            self.wfile.write(b'{"result":{"tools":[{"name":"test"}]}}')

    def do_DELETE(self):
        deletes.append(self.headers.get("Mcp-Session-Id"))
        self.send_response(204)
        self.end_headers()

with HTTPServer(("127.0.0.1", 0), Hub) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/mcp"
    for mode in ("/quit", "SIGINT", "EOF", "exit", "mount-error"):
        deletes = []
        args = [sys.executable, "-u", "bin/launch_ai_studio_model.py",
                "--no-shell", "--no-tools", "--no-search", "--chat", url]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              start_new_session=True) as proc:
            try:
                output = b""
                while b"you> " not in output:
                    assert select.select([proc.stdout], [], [], 20)[0]
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    assert chunk
                    output += chunk
                count = int(mode != "mount-error")
                assert f"shell=0 | fn=0 | chat={count} | search=off".encode() in output
                if mode == "SIGINT":
                    proc.send_signal(signal.SIGINT)
                elif mode == "EOF":
                    proc.stdin.close()
                else:
                    if mode == "mount-error":
                        assert deletes == ["a12-test"]
                    proc.stdin.write(b"exit\n" if mode == "exit" else b"/quit\n")
                    proc.stdin.flush()
                code = proc.wait(timeout=10)
                assert code == 0 and deletes == ["a12-test"], (code, deletes)
                print(mode, "PASS")
            finally:
                if proc.poll() is None:
                    proc.kill()
    server.shutdown()
