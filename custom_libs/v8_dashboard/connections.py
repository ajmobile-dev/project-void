"""Connections for the Void desktop (Andy, 12-17; mockup docs/references/v8-connections/connection-tabs-mockup.svg).

Each tab of the Void desk is a connection, loaded from a connect.json (configs/desktops/void/*.json). A new tab is
locked until its file is chosen and Connect is pressed; closing a tab ends its connection.

- Tab c1 is the desk's own connection: its Bridge, chats, tools, instruction sets, files and browser.
- Every other tab runs its own void_acp (its own broker port, 3191...) on the llama-server its file names
  (llama_server_url: already running, here or on another host; never started here). It has its own input.
- The selected tab owns the mic and the speakers: only its replies are spoken, and the prompt box sends to it.
- Every tab's model is told, with each message, what the other tabs are and what was said in them lately, and
  directs the dash with lines in its reply:
      @@label?          that tab's dash data (parameters, model, folder, recent messages)
      @@label: message  send the message to that tab's model; its reply comes back as the next message
  At most MAX_HOPS rounds of such lines run after one message typed in a tab.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from agy_acp import AcpClient
from v8_dashboard import desk

log = logging.getLogger("v8_dashboard.connections")

ROOT = Path("/python")
TEMPLATE_DIR = ROOT / "configs" / "desktops" / "void"
BASE_CONFIG = ROOT / "configs" / "init.void-desk.json"
BASE_PORT = 3190
MAX_HOPS = 4
RECENT = 6                 # messages of each other tab that every model is shown
CLIP = 600                 # characters of each of those
DIRECTIVE = re.compile(r"^\s*@@([\w.\-]+)\s*(\?|:)\s*(.*)$")
RESULTS = "[Connections] "         # a message the dash sends with the results of @@ lines
FROM = re.compile(r"^\[From ([\w.\-]+)\] ")   # a message another tab sent


def load(path: str) -> dict[str, Any]:
    """Read and check a connect.json. Raises ValueError with a reason the page can show."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise ValueError(f"no such file: {p}")
    try:
        data = json.loads(p.read_text())
    except ValueError as exc:
        raise ValueError(f"not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ValueError("the file must hold one JSON object")
    if data.get("backend", "void") != "void":
        raise ValueError(f"backend is {data.get('backend')!r}; connections are for the Void desktop only")
    data = {k: v for k, v in data.items() if not k.startswith("_")}
    data["label"] = str(data.get("label") or data.get("name") or p.stem)
    if not re.fullmatch(r"[\w.\-]+", data["label"]):
        raise ValueError(f"label {data['label']!r}: use letters, digits, '.', '-' or '_' (it is how the models "
                         "address the tab)")
    return data


def shown(data: dict[str, Any]) -> dict[str, Any]:
    """The connection data for the page and the models: never a key."""
    return {k: ("(set)" if k == "ai_studio_key" and v else v) for k, v in data.items()}


def write_config(cid: str, index: int, data: dict[str, Any]) -> Path:
    """This connection's void_acp config: the desk's own, with its broker port and the llama-server it names."""
    cfg = json.loads(BASE_CONFIG.read_text())
    cfg["server_name"] = f"void-desk-{cid}"
    cfg["port"] = BASE_PORT + index
    cfg["llama_server_url"] = str(data.get("llama_server_url") or cfg.get("llama_server_url") or "http://127.0.0.1:8090")
    cfg.setdefault("void_desk", {})["remote"] = True      # use the running llama-server; never start or stop one
    out = desk.STATE / "connections" / f"{cid}.json"
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    out.write_text(json.dumps(cfg, indent=2))
    return out


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= CLIP else text[:CLIP] + "…"


class Secondary:
    """One tab after the first: its own void_acp and one chat; typed to directly or messaged by another tab."""

    def __init__(self, mgr: ConnectionManager, cid: str, index: int, path: str, data: dict[str, Any]) -> None:
        self.mgr, self.cid, self.path, self.data = mgr, cid, path, data
        self.label = data["label"]
        self.cwd = str(data.get("cwd") or desk.WORKDIR)
        self.voice = str(data.get("voice") or "")       # its spoken voice ('' = the first tab's)
        self.config = write_config(cid, index, data)
        self.session = ""
        self.model = ""
        self.state = "connecting"
        self.transcript: list[dict[str, str]] = []
        self.busy = False
        self.hops = 0
        self.utt = 0                # the speaker's utterance for the reply being written (0: not spoken)
        self.queue: list[tuple[str, str, Any]] = []     # (text, who, done) waiting while busy
        self._reply: list[str] = []
        self._closing = False
        command = ["env", f"VOID_DESK_CONFIG={self.config}", str(ROOT / "bin" / "void_acp"), "--name", self.label]
        self.acp = AcpClient(cwd=self.cwd, on_message=self._on_message, on_exit=self._on_exit, command=command)

    def start(self) -> None:
        self.acp.start()
        self.acp.request("initialize", {"protocolVersion": 1, "clientCapabilities": {
            "fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}, self._initialized)

    def _initialized(self, resp: dict[str, Any]) -> None:
        if "error" in resp:
            return self._fail(f"initialize failed: {resp['error'].get('message')}")
        self.acp.request("session/new", {"cwd": self.cwd, "mcpServers": []}, self._session)

    def _session(self, resp: dict[str, Any]) -> None:
        if "error" in resp:
            return self._fail(f"could not open a chat: {resp['error'].get('message')}")
        r = resp.get("result") or {}
        self.session = r.get("sessionId", "")
        self.model = (r.get("models") or {}).get("currentModelId", "")
        self.state = "connected"
        self.mgr.state(self.cid)

    def _fail(self, why: str) -> None:
        self.state = "error"
        self.mgr.state(self.cid, error=why)

    def _on_message(self, msg: dict[str, Any]) -> None:
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "session/update":
            u = params.get("update") or {}
            if u.get("sessionUpdate") == "agent_message_chunk":
                c = u.get("content") or {}
                if c.get("type") == "text" and c.get("text"):
                    self._reply.append(c["text"])
                    self.mgr.chunk(self, c["text"])
        elif method == "session/request_permission":   # tools that ask run on the first tab only
            opts = params.get("options") or []
            reject = next((o["optionId"] for o in opts if str(o.get("kind", "")).startswith("reject")), None)
            title = (params.get("toolCall") or {}).get("title", "a tool")
            self.transcript.append({"role": "note", "text": f"Refused {title}: tools that ask run only on the first tab."})
            outcome = {"outcome": "selected", "optionId": reject} if reject else {"outcome": "cancelled"}
            self.acp.respond(msg.get("id"), {"outcome": outcome})
        elif "id" in msg and method:
            self.acp.respond_error(msg["id"], -32601, f"{method} not supported")

    def _on_exit(self, rc: int | None, stderr: str) -> None:
        if self._closing:
            return
        self.state = "error"
        self.busy = False
        self.mgr.state(self.cid, error=f"its back end exited (code {rc}): {stderr[-300:]}")

    def ask(self, text: str, who: str, done=None) -> None:
        """A message for this tab's model from `who` ('user', 'dash' or another tab's label); done(reply) after."""
        if self.state != "connected":
            if done:
                done(f"({self.label} is {self.state}; nothing was sent)")
            return
        if self.busy:
            self.queue.append((text, who, done))
            return
        if who == "user":
            self.hops = 0
        self.busy = True
        self._reply = []
        self.transcript.append({"role": "user", "who": who, "text": text})
        self.mgr.transcript(self.cid)
        self.mgr.reply_starts(self)
        context = self.mgr.context(self.cid)
        prompt = f"{context}\n\n---\n\n{text}" if context else text

        def finished(resp: dict[str, Any]) -> None:
            reply = "".join(self._reply).strip()
            if "error" in resp:
                reply = f"(error: {(resp['error'] or {}).get('message', 'error')})"
            self.transcript.append({"role": "agent", "text": reply or "(no reply)"})
            self.busy = False
            self.mgr.reply_ends(self)
            self.mgr.transcript(self.cid)
            if done:
                done(reply or "(no reply)")
            if "error" not in resp:
                self.mgr.directives(self.cid, reply)
            if self.queue:
                self.ask(*self.queue.pop(0))
        self.acp.request("session/prompt", {"sessionId": self.session,
                                            "prompt": [{"type": "text", "text": prompt}]}, finished)

    def set_cwd(self, path: str) -> None:
        self.cwd = path
        if self.session:
            self.acp.request("_v8/set_cwd", {"sessionId": self.session, "cwd": path})

    def cancel(self) -> None:
        if self.busy and self.session:
            self.acp.notify("session/cancel", {"sessionId": self.session})

    def dash_data(self) -> dict[str, Any]:
        return {"label": self.label, "state": self.state, "busy": self.busy, "model": self.model, "cwd": self.cwd,
                "file": self.path, "parameters": shown(self.data), "recent": self.transcript[-RECENT:]}

    def stop(self) -> None:
        self._closing = True
        self.acp.close()


class ConnectionManager(QObject):
    """The Void desk's tabs: c1 is the desk's own connection; c2... are Secondary connections."""

    _auto = Signal(str)            # a message for the first tab, from a reader thread to the GUI thread

    def __init__(self, win, bridge, apply_primary) -> None:
        super().__init__(win)
        self.win, self.bridge, self.apply_primary = win, bridge, apply_primary
        self.primary: dict[str, Any] | None = None       # {"path", "data", "label"}
        self.c1: list[dict[str, str]] = []              # what was said on the first tab (for the others to see)
        self.c1_hops = 0
        self.c1_waiting: list[Any] = []                 # done(reply) of tabs that sent the first tab a message
        self.c1_answering: Any = None                   # the done() the first tab's current turn answers
        self.others: dict[str, Secondary] = {}
        self.index = 0
        self.active = "c1"
        self._auto.connect(lambda text: self.bridge.emit("conn_auto", text=text))
        bridge.connBrowse.connect(self.browse)
        bridge.connConnect.connect(self.connect_tab)
        bridge.connClose.connect(self.close_tab)
        bridge.connSend.connect(self.send)
        bridge.connActive.connect(self.set_active)
        bridge.connStop.connect(self.stop_tab)
        bridge.userSent.connect(self._c1_sent)
        bridge.turnEnded.connect(self._c1_turn_ended)
        bridge.connFolder.connect(self.pick_folder)
        bridge.connVoice.connect(self.set_voice)
        bridge.speak_ok = lambda: self.active == "c1"
        bridge.before_speak = lambda: self._use_voice(self.bridge.voice.get("voice") or "")

    # ---- the page's requests ----
    @Slot(str)
    def browse(self, cid: str) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self.win, "Connection file (connect.json)", str(TEMPLATE_DIR),
                                              "Connection files (*.json);;All Files (*)")
        if path:
            self.bridge.emit("conn_path", id=cid, path=path)

    def _labels(self) -> list[str]:
        return ([self.primary["label"]] if self.primary else []) + [c.label for c in self.others.values()]

    @Slot(str, str)
    def connect_tab(self, cid: str, path: str) -> None:
        try:
            data = load(path)
        except ValueError as exc:
            self.bridge.emit("conn_state", id=cid, state="new", error=str(exc))
            return
        if data["label"].casefold() in [x.casefold() for x in self._labels()]:
            self.bridge.emit("conn_state", id=cid, state="new",
                             error=f"a tab labelled {data['label']!r} is already open; give this one its own label")
            return
        if cid == "c1":
            self.primary = {"path": path, "data": data, "label": data["label"]}
            try:
                self.apply_primary(data)
            except Exception as exc:   # noqa: BLE001
                self.primary = None
                self.bridge.emit("conn_state", id=cid, state="new", error=f"could not apply it: {exc}")
                return
            self.bridge.emit("conn_state", id=cid, state="connected", label=data["label"], path=path,
                             data=shown(data))
            return
        self.index += 1
        conn = Secondary(self, cid, self.index, path, data)
        self.others[cid] = conn
        self.bridge.emit("conn_state", id=cid, state="connecting", label=conn.label, path=path, data=shown(data))
        try:
            conn.start()
        except Exception as exc:   # noqa: BLE001
            self.others.pop(cid, None)
            self.bridge.emit("conn_state", id=cid, state="new", error=str(exc))

    @Slot(str)
    def close_tab(self, cid: str) -> None:
        if cid == "c1":
            self.primary = None
            self.c1.clear()
            self.bridge.lock()
        elif cid in self.others:
            c = self.others.pop(cid)
            if c.utt:
                self._end_speech(c)
            c.stop()
        self.bridge.emit("conn_closed", id=cid)

    @Slot(str, str)
    def send(self, cid: str, text: str) -> None:
        """Typed (or spoken) in a tab other than the first."""
        c = self.others.get(cid)
        if c and text.strip():
            c.ask(text.strip(), "user")

    @Slot(str)
    def pick_folder(self, cid: str) -> None:
        """The folder chip on a tab other than the first: that tab's model works there from now on."""
        c = self.others.get(cid)
        if not c:
            return
        from PySide6.QtWidgets import QFileDialog
        path = QFileDialog.getExistingDirectory(self.win, f"Working folder for {c.label}", c.cwd)
        if path:
            c.set_cwd(path)
            self.state(cid)
            self.bridge.emit("toast", text=f"{c.label} now works in {path}")

    @Slot(str, str)
    def set_voice(self, cid: str, voice: str) -> None:
        c = self.others.get(cid)
        if c:
            c.voice = voice
            self.state(cid)

    @Slot(str)
    def stop_tab(self, cid: str) -> None:
        c = self.others.get(cid)
        if c:
            c.cancel()

    @Slot(str)
    def set_active(self, cid: str) -> None:
        """The selected tab owns the mic and the speakers: what another tab is saying stops."""
        if cid == self.active:
            return
        self.active = cid
        self.bridge._silence()
        for c in self.others.values():
            if c.utt and c.cid != cid:
                self._end_speech(c)

    # ---- speech for the other tabs (the first tab's own goes through its Bridge) ----
    def _speaker(self):
        b = self.bridge
        return b.speaker if b.voice.get("enabled") and b._ensure_speaker() else None

    def reply_starts(self, c: Secondary) -> None:
        sp = self._speaker() if self.active == c.cid else None
        if sp:
            self.bridge._silence()
            self._use_voice(c.voice or self.bridge.voice.get("voice") or "")
            c.utt = sp.start()
            self.bridge.speaking[c.utt] = {"sid": "", "turn": {"utt": c.utt}, "conn": c.cid}
            self.bridge.emit("tts_start", utterance=c.utt)

    def _use_voice(self, voice: str) -> None:
        sp = self.bridge.speaker
        if sp and voice:            # every time: the first tab's own voice menu also sets the speaker's voice
            sp.set_voice(voice)

    def chunk(self, c: Secondary, text: str) -> None:
        if c.utt and self.bridge.speaker:
            self.bridge.speaker.feed(c.utt, text)
        self.bridge.emit("conn_chunk", id=c.cid, text=text)

    def reply_ends(self, c: Secondary) -> None:
        if c.utt and self.bridge.speaker:
            self.bridge.speaker.finish(c.utt)
        c.utt = 0

    def _end_speech(self, c: Secondary) -> None:
        if self.bridge.speaker:
            self.bridge.speaker.cancel()
        self.bridge.speaking.pop(c.utt, None)
        c.utt = 0

    # ---- from the connections (reader threads) ----
    def state(self, cid: str, error: str = "") -> None:
        c = self.others.get(cid)
        if c:
            self.bridge.emit("conn_state", id=cid, state=c.state, label=c.label, path=c.path, data=shown(c.data),
                             model=c.model, cwd=c.cwd, voice=c.voice, error=error)

    def transcript(self, cid: str) -> None:
        c = self.others.get(cid)
        if c:
            self.bridge.emit("conn_transcript", id=cid, items=c.transcript[-200:], busy=c.busy)

    # ---- what every model is told ----
    def _tabs(self) -> list[tuple[str, str, dict[str, Any], list[dict[str, str]]]]:
        """(id, label, facts, recent messages) of every connected tab."""
        out = []
        if self.primary:
            out.append(("c1", self.primary["label"], {"model": self.bridge.model_id or "?", "cwd": desk.WORKDIR,
                                                       "busy": self.bridge.busy}, self.c1[-RECENT:]))
        for c in self.others.values():
            out.append((c.cid, c.label, {"model": c.model or "?", "cwd": c.cwd, "busy": c.busy, "state": c.state},
                        c.transcript[-RECENT:]))
        return out

    def context(self, me: str) -> str:
        """Told to tab `me`'s model with each message while other tabs are open: who they are, what was said."""
        others = [t for t in self._tabs() if t[0] != me]
        if not others:
            return ""
        parts = []
        for _cid, label, facts, recent in others:
            head = f"## {label}: model {facts['model']}; folder {facts['cwd']}" + ("; busy" if facts.get("busy") else "")
            lines = [f"  {m.get('who') or m['role']}: {_clip(m['text'])}" for m in recent if m.get("text")]
            parts.append(head + ("\n" + "\n".join(lines) if lines else "\n  (nothing said yet)"))
        return ("[Other tabs open in this Void desktop. Each is its own model with its own chat. Recent messages:]\n\n"
                + "\n\n".join(parts) + "\n\nTo use them, put a line on its own in your reply:\n"
                "  @@LABEL?           read that tab's dash data (parameters, model, folder, recent messages)\n"
                "  @@LABEL: message   send the message to that tab's model\n"
                "The dash runs those lines after your reply and sends you the results as the next message. Use them "
                "only when the request needs another tab.")

    # ---- the first tab's chat ----
    def _c1_sent(self, text: str) -> None:
        m = FROM.match(text)
        if m:
            self.c1.append({"role": "user", "who": m.group(1), "text": text[m.end():]})
            self.c1_answering = self.c1_waiting.pop(0) if self.c1_waiting else None
        elif text.startswith(RESULTS):
            self.c1.append({"role": "user", "who": "dash", "text": text})
            self.c1_answering = None
        else:
            self.c1.append({"role": "user", "who": "user", "text": text})
            self.c1_hops = 0
            self.c1_answering = None

    def _c1_turn_ended(self, _sid: str, reply: str, stop: str) -> None:
        self.c1.append({"role": "agent", "text": reply})
        del self.c1[:-50]
        answering, self.c1_answering = self.c1_answering, None
        if answering:
            answering(reply if not stop.startswith("error") else f"({stop})")
        if not stop.startswith("error") and stop != "cancelled":
            self.directives("c1", reply)

    def _to_c1(self, text: str, sender: str, done) -> None:
        """Another tab messages the first: it shows there as a message from that tab; done(reply)."""
        self.c1_waiting.append(done)
        self._auto.emit(f"[From {sender}] {text}")

    # ---- @@ lines in any tab's reply ----
    def directives(self, src: str, reply: str) -> None:
        lines = [m for m in (DIRECTIVE.match(line) for line in reply.splitlines()) if m]
        if not lines:
            return
        me = self.others.get(src)
        hops = me.hops if me else self.c1_hops
        if hops >= MAX_HOPS:
            self.bridge.emit("toast", text=f"Connections: stopped after {MAX_HOPS} rounds; ask again to go on.")
            return
        if me:
            me.hops += 1
        else:
            self.c1_hops += 1
        sender = me.label if me else (self.primary or {}).get("label", "first tab")
        tabs = {label.casefold(): (cid, label, facts, recent) for cid, label, facts, recent in self._tabs() if cid != src}
        results: list[str] = [""] * len(lines)
        pending = [len(lines)]
        lock = threading.Lock()

        def finish(i: int, text: str) -> None:
            with lock:
                results[i] = text
                pending[0] -= 1
                last = pending[0] == 0
            if last:
                self._deliver(src, RESULTS + "Results of your lines:\n\n" + "\n\n".join(results))

        for i, m in enumerate(lines):
            label, kind, body = m.group(1), m.group(2), m.group(3).strip()
            t = tabs.get(label.casefold())
            if not t:
                finish(i, f"@@{label}: no other open tab has that label "
                          f"(open: {', '.join(x[1] for x in tabs.values()) or 'none'})")
                continue
            cid, name = t[0], t[1]
            if kind == "?":
                data = self.others[cid].dash_data() if cid in self.others else {
                    "label": name, "parameters": shown(self.primary["data"]), "file": self.primary["path"],
                    **t[2], "recent": t[3]}
                finish(i, f"@@{name}? dash data:\n{json.dumps(data, indent=2, ensure_ascii=False)}")
            elif not body:
                finish(i, f"@@{name}: (empty message; nothing was sent)")
            elif cid == "c1":
                self._to_c1(body, sender, lambda r, i=i, name=name: finish(i, f"Reply from {name}:\n{r}"))
            else:
                self.others[cid].ask(f"[From {sender}] {body}", sender,
                                     lambda r, i=i, name=name: finish(i, f"Reply from {name}:\n{r}"))

    def _deliver(self, src: str, text: str) -> None:
        if src == "c1":
            self._auto.emit(text)          # the page sends it on the first tab, so it shows there
        elif src in self.others:
            self.others[src].ask(text, "dash")

    def close(self) -> None:
        for c in list(self.others.values()):
            c.stop()
        self.others.clear()
