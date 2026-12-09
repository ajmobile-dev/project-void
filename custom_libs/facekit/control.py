"""Controller: every Face movement as a named command with JSON arguments, callable from any thread.

The HTTP server (server.py) and in-process callers use the same commands. Commands run on the Qt thread
(Face is not thread-safe): call() from another thread queues the command and waits; the app runs
drain() every frame. From the Qt thread itself, run() executes at once.

    ctl = Controller(face)
    ctl.call("set", {"name": "smile", "value": 0.6})
    ctl.call("speak", {"descriptor": {...}, "audio_path": "/tmp/hi.wav"})

Commands (arguments -> result) are listed in COMMANDS below and in README.md.
"""
import base64
import queue
import threading

from PySide6.QtCore import QBuffer, QIODevice

from . import channels as C

VERSION = 1


class CommandError(Exception):
    """A command was malformed or refused (HTTP 400)."""


class Controller:
    def __init__(self, face, view=None):
        self.face = face
        self.view = view                    # FaceView (frame, wireframe), optional
        self.thread = threading.get_ident()
        self._jobs = queue.Queue()
        self._subs = []                     # event subscriber queues
        self._subs_lock = threading.Lock()
        self._last_speak = None
        face.listeners.append(self._publish)

    # ------------------------------------------------------------------ threading
    def call(self, name, args=None, timeout=30.0):
        """Run a command; safe from any thread. Raises CommandError for bad input."""
        if threading.get_ident() == self.thread:
            return self.run(name, args)
        box, done = {}, threading.Event()
        self._jobs.put((name, args, box, done))
        if not done.wait(timeout):
            raise TimeoutError(f"{name}: the face did not answer in {timeout:.0f} s")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def drain(self):
        """Run queued commands (Qt thread, once per frame)."""
        while True:
            try:
                name, args, box, done = self._jobs.get_nowait()
            except queue.Empty:
                return
            try:
                box["result"] = self.run(name, args)
            except Exception as exc:  # noqa: BLE001  handed back to the calling thread
                box["error"] = exc
            done.set()

    def run(self, name, args=None):
        fn = COMMANDS.get(name)
        if fn is None:
            raise CommandError(f"unknown command {name!r} (have: {', '.join(sorted(COMMANDS))})")
        try:
            return fn(self, dict(args or {}))
        except CommandError:
            raise
        except (KeyError, ValueError, TypeError) as exc:
            raise CommandError(f"{name}: {exc.args[0] if exc.args else exc}") from exc

    # ------------------------------------------------------------------ events
    def subscribe(self):
        q = queue.Queue(maxsize=1000)
        with self._subs_lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q):
        with self._subs_lock:
            if q in self._subs:
                self._subs.remove(q)

    def _publish(self, ev):
        with self._subs_lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(ev)
            except queue.Full:
                pass


# ---------------------------------------------------------------------- commands

def _need(a, *keys):
    for k in keys:
        if k not in a:
            raise CommandError(f"missing argument {k!r}")


def _values(a):
    """{"name": n, "value": v} or {"values": {...}} -> dict."""
    if "values" in a:
        if not isinstance(a["values"], dict):
            raise CommandError("values must be an object")
        return a["values"]
    _need(a, "name", "value")
    return {a["name"]: a["value"]}


def cmd_info(c, a):
    f = c.face
    return {"version": VERSION, "model": f.path, "kind": f.kind, "ready": f.ready, "failed": f.failed,
            "channels": {n: list(v) for n, v in C.CHANNELS.items()}, "supported": f.supported(),
            "groups": {k: list(v) for k, v in C.GROUPS.items()}, "visemes": list(C.VISEMES),
            "expressions": list(C.EXPRESSIONS), "morphs": f.morph_names(),
            "gaze_limits": f.profile["gaze"], "commands": sorted(COMMANDS)}


def cmd_state(c, a):
    f = c.face
    cap = f.caption
    return {"values": {n: round(v, 4) for n, v in f.values.items()}, "morphs": dict(f.morph_values),
            "view": {"yaw": f.view_yaw, "pitch": f.view_pitch, "zoom": f.zoom,
                     "wire": bool(getattr(c.view, "wire", False))},
            "idle": {"sway": f.idle, "blink": f.auto_blink}, "speaking": f.speaking,
            "utterance": f._utt.id if f._utt is not None else None,
            "queued": [u.id for u in f._utt_queue],
            "word": cap[0][cap[1]] if cap and cap[1] >= 0 else None, "ready": f.ready}


def cmd_set(c, a):
    c.face.set_many(_values(a))
    return {"ok": True}


def cmd_animate(c, a):
    secs = float(a.get("seconds", 0.3))
    if "values" in a:
        for n, v in _values(a).items():
            c.face.animate(n, float(v), secs)
    else:
        _need(a, "name", "target")
        c.face.animate(a["name"], float(a["target"]), secs)
    return {"ok": True}


def cmd_blink(c, a):
    c.face.blink(a.get("seconds"))
    return {"ok": True}


def cmd_look_at(c, a):
    t = a.get("target")
    if t is not None and (not isinstance(t, (list, tuple)) or len(t) not in (2, 3)):
        raise CommandError("target must be null, [yaw, pitch] or [x, y, z]")
    c.face.look_at(None if t is None else [float(x) for x in t], float(a.get("seconds", 0.15)))
    return {"ok": True}


def cmd_express(c, a):
    _need(a, "name")
    c.face.express(a["name"], float(a.get("amount", 1.0)), float(a.get("seconds", 0.25)))
    return {"ok": True}


def cmd_reset(c, a):
    c.face.reset(float(a.get("seconds", 0.0)))
    return {"ok": True}


def cmd_set_morph(c, a):
    for n, v in _values(a).items():
        c.face.set_morph(n, v)
    return {"ok": True}


def cmd_view(c, a):
    f = c.face
    if "yaw" in a:
        f.view_yaw = float(a["yaw"])
    if "pitch" in a:
        f.view_pitch = max(-1.2, min(1.2, float(a["pitch"])))
    if "zoom" in a:
        f.zoom = max(1.0, min(8.0, float(a["zoom"])))
    if "wire" in a and c.view is not None:
        c.view.wire = bool(a["wire"]) and f.wire_supported
    return {"ok": True}


def cmd_idle(c, a):
    if "sway" in a:
        c.face.idle = bool(a["sway"])
    if "blink" in a:
        c.face.auto_blink = bool(a["blink"])
    if "wander" in a and c.view is not None:
        c.view.wander = bool(a["wander"])
    return {"ok": True}


def cmd_speak(c, a):
    """descriptor (object or JSON string), text, and audio as audio_path, audio_base64, or raw bytes
    (multipart upload: passed in by the server)."""
    extra = set(a) - {"descriptor", "text", "audio_path", "audio_base64", "_audio"}
    if extra:
        raise CommandError(f"speak: unknown arguments {sorted(extra)} (descriptor keys go inside 'descriptor')")
    audio = a.get("_audio")
    if audio is None and a.get("audio_base64"):
        audio = base64.b64decode(a["audio_base64"])
    if audio is None and a.get("audio_path"):
        audio = str(a["audio_path"])
    uid = c.face.speak(a.get("descriptor"), audio, a.get("text"))
    c._last_speak = (a.get("descriptor"), audio, a.get("text"))
    return {"ok": True, "id": uid}


def cmd_replay(c, a):
    if c._last_speak is None:
        raise CommandError("nothing has been spoken yet")
    d, audio, text = c._last_speak
    return {"ok": True, "id": c.face.speak(d, audio, text)}


def cmd_stop(c, a):
    c.face.stop_speaking()
    return {"ok": True}


def cmd_frame(c, a):
    """The last frame as PNG bytes (server: image/png)."""
    img = getattr(c.view, "img", None)
    if img is None:
        raise CommandError("no frame yet")
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG", 90)                 # light compression: grabbing a frame must not stall the face
    return bytes(buf.data())


COMMANDS = {
    "info": cmd_info, "state": cmd_state,
    "set": cmd_set, "set_many": cmd_set, "animate": cmd_animate, "blink": cmd_blink, "look_at": cmd_look_at,
    "express": cmd_express, "reset": cmd_reset, "set_morph": cmd_set_morph, "view": cmd_view, "idle": cmd_idle,
    "speak": cmd_speak, "replay": cmd_replay, "stop": cmd_stop, "frame": cmd_frame,
}
