"""HTTP control server for a Face: JSON in, JSON out, events as a Server-Sent Events stream.

    POST /v1/<command>        JSON body with the command's arguments (control.COMMANDS)
    POST /v1/speak            JSON {descriptor, text, audio_path | audio_base64}, or multipart/form-data
                              with parts descriptor (JSON), text and audio (the file's bytes)
    GET  /v1/info | /v1/state the same as POST with no arguments
    GET  /v1/frame.png        the last rendered frame
    GET  /v1/events           text/event-stream: speech_queued, speech_start, word, speech_end, error

Binds to 127.0.0.1 unless told otherwise; any other address needs a token (Authorization: Bearer <token>,
or ?token=). audio_path is read by the app, so it must be a path on the app's machine.
"""
import json
import queue
import threading
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .control import CommandError

MAX_BODY = 64 * 1024 * 1024
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class ControlServer:
    def __init__(self, controller, host="127.0.0.1", port=8765, token=None):
        if host not in LOOPBACK and not token:
            raise ValueError(f"listening on {host} needs a token (--token)")
        self.controller, self.token = controller, token
        handler = type("Handler", (_Handler,), {"server_ref": self})
        self.httpd = ThreadingHTTPServer((host, port), handler)
        self.httpd.daemon_threads = True
        self.address = self.httpd.server_address[:2]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class _Handler(BaseHTTPRequestHandler):
    server_ref = None
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):          # quiet; the app logs what matters
        pass

    # ------------------------------------------------------------------ plumbing
    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _authorised(self, query):
        tok = self.server_ref.token
        if not tok:
            return True
        given = self.headers.get("Authorization", "").removeprefix("Bearer ").strip() or query.get("token", [""])[0]
        if given != tok:
            self._send(401, {"error": "missing or wrong token"})
            return False
        return True

    def _route(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        parts = [p for p in u.path.split("/") if p]
        if len(parts) != 2 or parts[0] != "v1":
            self._send(404, {"error": "use /v1/<command>"})
            return None, None
        return parts[1], q

    def _run(self, name, args):
        try:
            result = self.server_ref.controller.call(name, args)
        except CommandError as exc:
            self._send(400, {"error": str(exc)})
            return
        except TimeoutError as exc:
            self._send(503, {"error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001  reported to the caller
            self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
            return
        if isinstance(result, bytes):
            self._send(200, result, "image/png")
        else:
            self._send(200, result)

    # ------------------------------------------------------------------ verbs
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        name, q = self._route()
        if name is None or not self._authorised(q):
            return
        if name == "events":
            self._events()
        elif name in ("frame.png", "frame"):
            self._run("frame", {})
        elif name in ("info", "state"):
            self._run(name, {})
        else:
            self._send(405, {"error": f"use POST for {name}"})

    def do_POST(self):
        name, q = self._route()
        if name is None or not self._authorised(q):
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            self._send(413, {"error": f"body over {MAX_BODY >> 20} MB"})
            return
        body = self.rfile.read(n) if n else b""
        ctype = self.headers.get("Content-Type", "")
        try:
            if ctype.startswith("multipart/form-data"):
                args = _multipart(ctype, body)
            else:
                args = json.loads(body.decode("utf-8")) if body.strip() else {}
                if not isinstance(args, dict):
                    raise ValueError("the body must be a JSON object")
        except ValueError as exc:
            self._send(400, {"error": f"bad body: {exc}"})
            return
        self._run(name, args)

    def _events(self):
        ctl = self.server_ref.controller
        sub = ctl.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(b": facekit events\n\n")
            self.wfile.flush()
            while True:
                try:
                    ev = sub.get(timeout=15.0)
                    msg = f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n"
                except queue.Empty:
                    msg = ": keepalive\n\n"
                self.wfile.write(msg.encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            ctl.unsubscribe(sub)
            self.close_connection = True


def _multipart(ctype, body):
    msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + body)
    if not msg.is_multipart():
        raise ValueError("multipart body could not be read")
    args = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        data = part.get_payload(decode=True) or b""
        if name == "audio":
            args["_audio"] = data
        elif name == "descriptor":
            args["descriptor"] = json.loads(data.decode("utf-8")) if data.strip() else None
        elif name in ("text", "audio_path"):
            args[name] = data.decode("utf-8")
        else:
            raise ValueError(f"unknown form field {name!r} (descriptor, text, audio, audio_path)")
    return args
