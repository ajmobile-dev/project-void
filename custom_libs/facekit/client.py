"""FaceClient: drive a running face app (python -m facekit.app) from another program. Standard library only,
so the file can be copied into any project.

    from facekit.client import FaceClient
    face = FaceClient()                                  # http://127.0.0.1:8765
    face.set("smile", 0.6)
    face.animate("head_yaw", 0.3, seconds=0.8)
    face.speak({"text": "Hello there."}, audio="/tmp/hello.wav")     # path: read by the app
    face.speak({"text": "Hello there."}, audio=wav_bytes)            # bytes: uploaded
    for ev in face.events():                             # speech_start, word, speech_end, ...
        print(ev)

Command line:  python -m facekit.client <command> ['{"json": "args"}']
               python -m facekit.client speak --audio hello.wav --text "Hello there." [--wait]
"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid


class FaceError(Exception):
    pass


class FaceClient:
    def __init__(self, url="http://127.0.0.1:8765", token=None, timeout=35.0):
        self.url = url.rstrip("/")
        self.token = token or os.environ.get("FACEKIT_TOKEN")
        self.timeout = timeout

    # ------------------------------------------------------------------ transport
    def _request(self, method, name, body=None, ctype="application/json"):
        req = urllib.request.Request(f"{self.url}/v1/{name}", data=body, method=method)
        if body is not None:
            req.add_header("Content-Type", ctype)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = r.read()
                return data if r.headers.get("Content-Type", "").startswith("image/") else json.loads(data)
        except urllib.error.HTTPError as exc:
            try:
                msg = json.loads(exc.read()).get("error", exc.reason)
            except ValueError:
                msg = exc.reason
            raise FaceError(msg) from None

    def call(self, command, /, **args):
        """Any command by name (see info()["commands"])."""
        return self._request("POST", command, json.dumps(args).encode())

    @property
    def _local(self):
        host = self.url.split("//", 1)[-1].split("/", 1)[0].rsplit(":", 1)[0].strip("[]")
        return host in ("127.0.0.1", "localhost", "::1")

    # ------------------------------------------------------------------ commands
    def info(self):
        return self._request("GET", "info")

    def state(self):
        return self._request("GET", "state")

    def set(self, name, value):
        return self.call("set", name=name, value=value)

    def set_many(self, values):
        return self.call("set", values=values)

    def animate(self, name, target, seconds=0.3):
        return self.call("animate", name=name, target=target, seconds=seconds)

    def animate_many(self, values, seconds=0.3):
        return self.call("animate", values=values, seconds=seconds)

    def blink(self, seconds=None):
        return self.call("blink", **({"seconds": seconds} if seconds else {}))

    def look_at(self, target=None, seconds=0.15):
        return self.call("look_at", target=None if target is None else list(target), seconds=seconds)

    def express(self, name, amount=1.0, seconds=0.25):
        return self.call("express", name=name, amount=amount, seconds=seconds)

    def reset(self, seconds=0.0):
        return self.call("reset", seconds=seconds)

    def set_morph(self, name, value):
        return self.call("set_morph", name=name, value=value)

    def view(self, **kw):
        """yaw, pitch (rad), zoom (1..8), wire (bool)."""
        return self.call("view", **kw)

    def idle(self, **kw):
        """sway, blink, wander (bools)."""
        return self.call("idle", **kw)

    def speak(self, descriptor=None, audio=None, text=None, upload=None):
        """descriptor: dict, JSON string or .json path; audio: path or bytes (or None for a silent
        descriptor). A path is sent as a path when the app is on this machine, else uploaded
        (upload=True/False forces it). Returns the utterance id."""
        if isinstance(descriptor, (str, os.PathLike)) and not str(descriptor).lstrip().startswith(("{", "[")):
            with open(descriptor, encoding="utf-8") as fh:
                descriptor = json.load(fh)
        elif isinstance(descriptor, str):
            descriptor = json.loads(descriptor)
        if isinstance(audio, (str, os.PathLike)):
            if upload or (upload is None and not self._local):
                with open(audio, "rb") as fh:
                    audio = fh.read()
            else:
                args = {"descriptor": descriptor, "audio_path": os.path.abspath(audio)}
                if text is not None:
                    args["text"] = text
                return self.call("speak", **args)["id"]
        if audio is None:
            args = {"descriptor": descriptor}
            if text is not None:
                args["text"] = text
            return self.call("speak", **args)["id"]
        boundary = uuid.uuid4().hex
        parts = [("descriptor", "application/json", json.dumps(descriptor).encode(), None)]
        if text is not None:
            parts.append(("text", "text/plain; charset=utf-8", text.encode(), None))
        parts.append(("audio", "application/octet-stream", bytes(audio), "audio"))
        body = b""
        for name, ctype, data, filename in parts:
            fn = f'; filename="{filename}"' if filename else ""
            body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"{fn}\r\n"
                     f"Content-Type: {ctype}\r\n\r\n").encode() + data + b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        return self._request("POST", "speak", body, f"multipart/form-data; boundary={boundary}")["id"]

    def stop(self):
        return self.call("stop")

    def replay(self):
        return self.call("replay")["id"]

    def frame(self):
        """The last rendered frame as PNG bytes."""
        return self._request("GET", "frame.png")

    def events(self, timeout=None):
        """Yield event dicts from the app as they happen (blocks; timeout in seconds between events)."""
        req = urllib.request.Request(f"{self.url}/v1/events")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = None
            for raw in r:
                line = raw.decode("utf-8").rstrip("\r\n")
                if line.startswith("data:"):
                    data = line[5:].strip()
                elif not line and data:
                    yield json.loads(data)
                    data = None

    def wait_until_done(self, uid, timeout=None):
        """Block until utterance uid ends; returns its speech_end event."""
        for ev in self.events(timeout):
            if ev.get("type") == "speech_end" and ev.get("id") == uid:
                return ev
        return None


def _main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m facekit.client")
    ap.add_argument("command")
    ap.add_argument("args", nargs="?", help="JSON object of arguments")
    ap.add_argument("--url", default=os.environ.get("FACEKIT_URL", "http://127.0.0.1:8765"))
    ap.add_argument("--audio")
    ap.add_argument("--text")
    ap.add_argument("--descriptor", help="JSON string or .json file")
    ap.add_argument("--upload", action="store_true", help="send the audio bytes, not the path")
    ap.add_argument("--wait", action="store_true", help="speak: wait for the end, printing events")
    ap.add_argument("--out", help="frame: write the PNG here")
    a = ap.parse_args(argv)
    c = FaceClient(a.url)
    if a.command == "speak":
        import queue
        import threading
        import time
        evs = queue.Queue()
        if a.wait:                                      # subscribe first so no event is missed
            threading.Thread(target=lambda: [evs.put(e) for e in c.events()], daemon=True).start()
            time.sleep(0.3)
        uid = c.speak(a.descriptor, a.audio, a.text, upload=a.upload or None)
        print(json.dumps({"id": uid}), flush=True)
        while a.wait:
            ev = evs.get()
            if ev.get("id") == uid:
                print(json.dumps(ev), flush=True)
                if ev["type"] == "speech_end":
                    break
        return 0
    if a.command == "frame":
        data = c.frame()
        with open(a.out or "frame.png", "wb") as fh:
            fh.write(data)
        print(a.out or "frame.png")
        return 0
    if a.command == "events":
        for ev in c.events():
            print(json.dumps(ev), flush=True)
        return 0
    args = json.loads(a.args) if a.args else {}
    print(json.dumps(c._request("GET", a.command) if a.command in ("info", "state") and not args
                     else c.call(a.command, **args), indent=1))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main(sys.argv[1:]))
    except FaceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
