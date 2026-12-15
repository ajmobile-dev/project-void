"""v8 dashboard: the chat bridge, copied from bin/gideon_desk (the Gideon desk's Bridge and helpers).

The desk page (custom_libs/v8_dashboard/web) talks to this Bridge over QWebChannel; the Bridge drives an ACP back
end (agy, gemma_acp or void_acp) and keeps chats in SQLite. Changes from the desk's copy, for v8:
  - no QML window or main(): bin/v8_dashboard builds a Qt Widgets window around the page;
  - v8's own state folder and chat databases, so the desk's chats and settings are not touched;
  - hooks for the dash (bin/v8_dashboard): a hidden context block on each prompt (staged files, the Browser tab),
    browser action blocks held back from the chat and the voice, a turn-end signal, and dash-originated turns.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import shutil
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]   # /python
sys.path.insert(0, str(ROOT / "custom_libs"))

from agy_acp import AcpClient  # noqa: E402
from chat_sqlite import DB_DIR, ChatDB  # noqa: E402

from PySide6.QtCore import QObject, QUrl, Signal, Slot  # noqa: E402
from PySide6.QtGui import QDesktopServices, QGuiApplication  # noqa: E402

WORKDIR = os.environ.get("GIDEON_DESK_CWD", "/python")
USER = os.environ.get("GIDEON_DESK_USER", "")   # empty: no personal greeting
# The two back ends. Both speak ACP; only the command, the default model and the page differ.
BACKENDS = {
    "agy": {"name": "Gideon", "assets": "gideon_desk", "background": "#ffffff",
            "hub": {"command": [sys.executable, str(ROOT / "bin" / "gideon_agent")], "cwd": "/python/gemini"},
            "model": os.environ.get("GIDEON_DESK_MODEL", "gemini-4-hydrogen-high"), "command": None},
    "gemma": {"name": "Gemma", "assets": "gemma_desk", "background": "#ffffff",
              "model": os.environ.get("GEMMA_DESK_MODEL", ""),   # empty: start on <select model>
              "command": [str(ROOT / "bin" / "gemma_acp")],
              "hub": {"command": [sys.executable, str(ROOT / "bin" / "gemma_agent"),
                                  "--name", os.environ.get("GEMMA_NAME", "gemma")], "cwd": "/python"}},
    # Local Gemma 4 GGUFs: bin/void_acp starts llama-server and the gemma4_server broker (docs/void-desk.md).
    "void": {"name": "Void", "assets": "void_desk", "background": "#ffffff",
             "model": os.environ.get("VOID_DESK_MODEL", ""),   # empty: whatever void_acp has loaded
             "command": [str(ROOT / "bin" / "void_acp")],
             "hub": {"command": [sys.executable, str(ROOT / "bin" / "void_agent"),
                                 "--name", os.environ.get("VOID_NAME", "void-desk")], "cwd": "/python"}},
}
ASSETS = ROOT / "custom_libs" / "v8_dashboard" / "web"
STATE = Path.home() / ".local/state/v8-dashboard"   # v8 settings; the desk keeps ~/.local/state/gideon-desk
MODEL = BACKENDS["agy"]["model"]
AGENT = BACKENDS["agy"]["name"]
BACKEND = "agy"
NAME = ""   # --name; without it the assistant's entries are signed with the model's name
INSTR = STATE / "agy-instructions.json"
INSTR_OPEN, INSTR_CLOSE = "⟦instruction-sets⟧", "⟦/instruction-sets⟧"   # the page hides this block in chat bubbles
INSTR_FILE_MAX = 200_000
INSTR_TOTAL_MAX = 600_000
WHISPER = os.environ.get("GIDEON_DESK_WHISPER", "small.en")
def _voice_file() -> Path:      # spoken replies: on/off, hands-free, voice; one file per desk
    return STATE / f"{BACKEND}-voice.json"
VOICE_DEFAULT = os.environ.get("GIDEON_DESK_VOICE", "")   # empty: the engine's own default (Pocket TTS: alba)

log = logging.getLogger("v8_dashboard")


class Bridge(QObject):
    """Everything the page can ask for. Events go back as JSON on `event`."""

    event = Signal(str)
    pickFiles = Signal()          # the window opens its file dialog
    dropTarget = Signal(bool)     # the window takes file drops while the Instruction Sets tab is open
    # v8: for the dash (bin/v8_dashboard)
    turnEnded = Signal(str, str, str)   # session id, the reply's whole text (action block included), stop reason
    actionAnswered = Signal(int, bool)  # a browser action card: approved or not
    panelRequested = Signal(str)        # a nav tab of the dash: files, browser, hub, settings ('' closes the dock)

    def __init__(self, command: list[str] | None = None) -> None:
        super().__init__()
        self.acp = AcpClient(cwd=WORKDIR, on_message=self._on_acp, on_exit=self._on_exit, command=command)
        self.session_id = ""
        self.busy = False
        self.permissions: dict[str, Any] = {}   # our id -> agy request id
        self._perm_seq = 0
        self._whisper = None
        self._whisper_lock = threading.Lock()
        self.models: list[dict[str, str]] = []
        self.modes: list[dict[str, str]] = []
        self.autoprompt = ""
        self.sent_instr: dict[str, str] = {}   # session id -> hash of the instruction sets it was last sent
        try:
            self.instr: dict[str, Any] = json.loads(INSTR.read_text())
        except (OSError, ValueError):
            self.instr = {}
        self.instr = {"files": [f for f in self.instr.get("files", []) if isinstance(f, dict) and f.get("path")],
                      "supplemental_text": str(self.instr.get("supplemental_text", ""))}
        self.db = ChatDB(DB_DIR / f"v8_{BACKEND}.db", backend=BACKEND)   # chats, entries, vectors
        self.db.start_embedder()
        self.model_id = ""
        self.turn: dict[str, Any] | None = None   # the turn being recorded: {"sid", "updates"}
        self.replaying = ""   # a session/load in flight: its replay is dropped, the page draws the chat from SQLite
        # Spoken replies (docs/gideon-desk-voice.md). desk_voice.Speaker does the TTS; the page plays the audio,
        # so Chromium's echo canceller has the reference and barge-in can listen while Gideon speaks.
        try:
            saved = json.loads(_voice_file().read_text())
        except (OSError, ValueError):
            saved = {}
        self.voice = {"enabled": bool(saved.get("enabled", False)), "handsfree": bool(saved.get("handsfree", False)),
                      "voice": str(saved.get("voice") or VOICE_DEFAULT),
                      "echo": bool(saved.get("echo", False)), "echo_amount": _echo_amount(saved.get("echo_amount", 0.0))}
        self.voice["voice"] = _resolve_voice(self.voice["voice"])   # a saved Google voice becomes a Pocket one
        self.autonomy = _load_autonomy()
        self._pending_options: dict[str, str | None] = {}
        self.speaker = None          # created when voice is on (warms the TTS client before the first reply)
        self._speaker_lock = threading.Lock()
        self.speaking: dict[int, dict[str, Any]] = {}   # utterance -> {"sid", "turn"}
        # v8 hooks, set by the dash. context_hook(sid, text) -> hidden context for this prompt ('' for none);
        # route_hook(text) -> True when the dash took the message itself (@name to the hub).
        self.context_hook = None
        self.route_hook = None
        self.turn_spoken: dict[int, dict[str, Any]] = {}  # interrupted while still being written: added on save

    def _model_name(self) -> str:
        return next((m["name"] for m in self.models if m["id"] == self.model_id), self.model_id) or "assistant"

    # ---- to the page -------------------------------------------------------
    def emit(self, kind: str, **data: Any) -> None:
        data["type"] = kind
        self.event.emit(json.dumps(data, ensure_ascii=False))

    # ---- agy ---------------------------------------------------------------
    def _on_exit(self, rc: int | None, stderr: str) -> None:
        log.warning("agy acp exited rc=%s %s", rc, stderr[-500:])
        self.busy = False
        self.session_id = ""
        self.emit("agent_down", detail=f"agy exited (code {rc}). Start a new chat to restart it.")

    def _on_acp(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "session/update":
            sid = params.get("sessionId")
            update = params.get("update") or {}
            if sid == self.replaying:
                return
            if update.get("sessionUpdate") == "session_info_update" and sid and update.get("title"):
                self.db.set_title(sid, update["title"])          # never over a rename
            turn = self.turn
            if turn and sid == turn["sid"] and update.get("sessionUpdate") != "user_message_chunk":
                turn["updates"].append(update)
                if update.get("sessionUpdate") != "agent_message_chunk" and sid == self.session_id:
                    self._flush_hold(turn)       # a held "[" or "{" was plain text after all
                if update.get("sessionUpdate") == "agent_message_chunk":
                    turn["last_chunk"] = update
                    raw = (update.get("content") or {}).get("text") or ""
                    text = turn["hold"].feed(raw)          # v8: an action block is held back (ActionHoldback)
                    if text != raw:
                        update = {**update, "content": {**(update.get("content") or {}), "text": text}}
                    if turn.get("utt") and text:
                        _vlog("feed", len(text))
                        self.speaker.feed(turn["utt"], text)
                    if not text:
                        return
            if sid not in (None, self.session_id):
                return
            self.emit("update", update=update)
        elif method == "void/status":          # void_acp: llama-server / broker progress (not part of ACP)
            if params.get("ready") and params.get("model"):
                self.model_id = params["model"]
            self.emit("agent_status", text=params.get("text", ""), ready=bool(params.get("ready")),
                      model=params.get("model", ""), error=str(params.get("text", "")).startswith("The local model"))
        elif method == "session/request_permission":
            if self.autonomy:
                option = _allow_option(params.get("options") or [])
                if option:
                    title = (params.get("toolCall") or {}).get("title") or "tool call"
                    logging.info("Full autonomy: approved %s", str(title)[:120])
                    self.acp.respond(msg.get("id"), {"outcome": {"outcome": "selected", "optionId": option}})
                    return
            self._perm_seq += 1
            pid = f"p{self._perm_seq}"
            self.permissions[pid] = msg.get("id")
            self._pending_options[pid] = _allow_option(params.get("options") or [])
            self.emit("permission", id=pid, toolCall=params.get("toolCall") or {},
                      options=params.get("options") or [])
        elif "id" in msg:
            # A request we do not support (fs/terminal are not advertised).
            self.acp.respond_error(msg["id"], -32601, f"{method} not supported")

    def _start_agent(self, then) -> None:
        if self.acp.alive:
            then()
            return
        self.acp.start()

        def initialized(resp: dict[str, Any]) -> None:
            if "error" in resp:
                self.emit("error", detail=f"agy initialize failed: {resp['error']}")
                return
            info = (resp.get("result") or {}).get("agentInfo") or {}
            self.emit("agent_up", agent=info)
            then()

        self.acp.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
        }, initialized)

    def _session_ready(self, resp: dict[str, Any], replay: bool = False) -> None:
        self.replaying = ""
        if "error" in resp:
            self.emit("error", detail=f"Could not open the chat: {resp['error'].get('message')}")
            return
        result = resp.get("result") or {}
        if result.get("sessionId"):
            self.session_id = result["sessionId"]
        models = result.get("models") or {}
        modes = result.get("modes") or {}
        self.models = [{"id": m["modelId"], "name": m.get("name", m["modelId"])}
                       for m in models.get("availableModels") or []] or self.models
        self.modes = [{"id": m["id"], "name": m.get("name", m["id"]),
                       "description": m.get("description", "")}
                      for m in modes.get("availableModes") or []] or self.modes
        current_model = models.get("currentModelId", MODEL)
        if not replay and current_model != MODEL and any(m["id"] == MODEL for m in self.models):
            self.acp.request("session/set_model", {"sessionId": self.session_id, "modelId": MODEL})
            current_model = MODEL
        self.model_id = current_model or ""
        self.emit("session", sessionId=self.session_id, models=self.models, modes=self.modes,
                  model=current_model, mode=modes.get("currentModeId", "default"), replay=replay)
        if self.autoprompt and not replay:
            self.emit("autoprompt", text=self.autoprompt)
            self.autoprompt = ""
        self.refresh_sessions()

    # ---- slots the page calls ---------------------------------------------
    # ---- Instruction Sets tab (the same panel as v7's: checked files + supplemental text) ----------------------
    def _save_instr(self) -> None:
        INSTR.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = INSTR.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.instr, indent=1))
        tmp.replace(INSTR)
        self._emit_instr()

    def _emit_instr(self) -> None:
        home = str(Path.home())
        files = []
        for f in self.instr["files"]:
            p = Path(f["path"])
            parent = str(p.parent)
            if parent == home or parent.startswith(home + "/"):
                parent = "~" + parent[len(home):]
            files.append({"path": f["path"], "name": p.name, "dir": parent,
                          "enabled": bool(f.get("enabled", True)), "exists": p.is_file()})
        self.emit("instructions", files=files, supplemental_text=self.instr["supplemental_text"])

    @Slot()
    def get_instructions(self) -> None:
        self._emit_instr()

    @Slot(bool)
    def set_drop_target(self, on: bool) -> None:
        self.dropTarget.emit(bool(on))

    @Slot()
    def pick_instruction_files(self) -> None:
        self.pickFiles.emit()

    @Slot(list)
    def add_instruction_urls(self, urls: list) -> None:
        have = {f["path"] for f in self.instr["files"]}
        added = 0
        for u in urls:
            path = QUrl(str(u)).toLocalFile() if str(u).startswith("file:") else str(u)
            path = os.path.abspath(path) if path else ""
            if path and os.path.isfile(path) and path not in have:
                self.instr["files"].append({"path": path, "enabled": True})
                have.add(path)
                added += 1
        if added:
            self._save_instr()
        elif urls:
            self.emit("toast", text="Already in the list, or not a file")

    @Slot(str, bool)
    def set_instruction_enabled(self, path: str, enabled: bool) -> None:
        for f in self.instr["files"]:
            if f["path"] == path:
                f["enabled"] = bool(enabled)
        self._save_instr()

    @Slot(str)
    def remove_instruction(self, path: str) -> None:
        self.instr["files"] = [f for f in self.instr["files"] if f["path"] != path]
        self._save_instr()

    @Slot()
    def clear_instruction_files(self) -> None:
        self.instr["files"] = []
        self._save_instr()

    @Slot(str)
    def set_supplemental(self, text: str) -> None:
        if text != self.instr["supplemental_text"]:
            self.instr["supplemental_text"] = text
            self._save_instr()

    def _instruction_text(self) -> str:
        """The enabled files and the supplemental text, as the model is sent them ('' when there are none)."""
        parts, total = [], 0
        for f in self.instr["files"]:
            if not f.get("enabled", True):
                continue
            try:
                with open(f["path"], "rb") as fh:
                    body = fh.read(INSTR_FILE_MAX + 1)
                text = body[:INSTR_FILE_MAX].decode("utf-8", "replace")
                if len(body) > INSTR_FILE_MAX:
                    text += f"\n[... cut at {INSTR_FILE_MAX // 1000} KB]"
            except OSError as exc:
                text = f"[could not read: {exc.strerror}]"
            if total + len(text) > INSTR_TOTAL_MAX:
                parts.append(f"--- file: {f['path']} ---\n[left out: the instruction sets are over {INSTR_TOTAL_MAX // 1000} KB]")
                continue
            total += len(text)
            parts.append(f"--- file: {f['path']} ---\n{text.strip()}")
        supp = self.instr["supplemental_text"].strip()
        if supp:
            parts.append(f"--- supplemental instructions ---\n{supp}")
        return "\n\n".join(parts)

    def _with_instructions(self, sid: str, text: str) -> str:
        """Put the instruction sets in front of a prompt when this chat has not been sent the current ones yet."""
        body = self._instruction_text()
        key = hashlib.sha256(body.encode()).hexdigest()
        previous = self.sent_instr.get(sid)
        self.sent_instr[sid] = key
        if previous == key or (not body and previous is None):
            return text
        who = f"{USER}'s" if USER else "the user's"
        if body:
            head = (f"Instruction sets from {who} desk app (its Instruction Sets tab). Follow them from this message "
                    "on; a newer set replaces this one.")
        else:
            head, body = "The instruction sets were cleared in the desk app; the earlier ones no longer apply.", ""
        return f"{INSTR_OPEN}\n{head}\n\n{body}\n{INSTR_CLOSE}\n\n{text}"

    @Slot()
    def ready(self) -> None:
        self.emit("hello", user=USER, cwd=WORKDIR, agent=AGENT)
        self.emit("voice_settings", **self.voice, available=_voice_module() is not None)
        self.emit("autonomy", on=self.autonomy)
        if self.voice["enabled"]:
            self._warm_speaker()
        self._emit_instr()
        self._start_agent(self.new_chat)

    @Slot()
    def new_chat(self) -> None:
        self._deny_pending()
        self._silence()
        self.busy = False
        self._start_agent(lambda: self.acp.request(
            "session/new", {"cwd": WORKDIR, "mcpServers": []}, self._session_ready))

    @Slot(str)
    def load_chat(self, session_id: str) -> None:
        if not session_id or self.busy:
            return
        self._deny_pending()
        self._silence()
        self.session_id = session_id
        self.emit("loading", sessionId=session_id)
        for e in self.db.entries(session_id):         # draw the chat from the cache
            if e["role"] == "user":
                self.emit("update", update={"sessionUpdate": "user_message_chunk", "newMessage": True,
                                            "content": {"type": "text", "text": e["text"]}})
                continue
            updates = (e["response"] or {}).get("updates") or [
                {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": e["text"]}}]
            for u in updates:
                self.emit("update", update=u)
        self.replaying = session_id   # the agent restores its own context; its replay is not drawn twice
        self._start_agent(lambda: self.acp.request(
            "session/load", {"sessionId": session_id, "cwd": WORKDIR, "mcpServers": []},
            lambda r: self._session_ready(r, replay=True)))

    @Slot()
    def refresh_sessions(self) -> None:
        mine, archived = [], []
        for c in self.db.list_chats(cwd=WORKDIR):
            row = {"id": c["id"], "title": c["title"] or "Untitled", "renamed": bool(c["renamed"]),
                   "updatedAt": c["updated"]}
            (archived if c["archived"] else mine).append(row)
        self.emit("sessions", sessions=mine[:40], archived=archived[:100], current=self.session_id)

    @Slot(str)
    def search_chats(self, text: str) -> None:
        """Search every saved message by meaning (embedding) and by word; one best hit per chat."""
        def run() -> None:
            try:
                hits = self.db.search(text, limit=20, cwd=WORKDIR)
                self.emit("search_results", query=text, results=hits)
            except Exception as exc:
                log.exception("search failed")
                self.emit("search_results", query=text, results=[], error=str(exc))
        threading.Thread(target=run, daemon=True).start()

    @Slot(str, str)
    def rename_chat(self, session_id: str, title: str) -> None:
        if session_id:
            self.db.set_title(session_id, title, by_user=True)
            self.refresh_sessions()

    @Slot(str, bool)
    def archive_chat(self, session_id: str, archived: bool) -> None:
        if not session_id:
            return
        self.db.set_archived(session_id, archived)
        if archived and session_id == self.session_id and not self.busy:
            self.new_chat()
        self.refresh_sessions()

    @Slot(str)
    def delete_chat(self, session_id: str) -> None:
        """Delete a saved chat for good (the page asks first): its SQLite rows and the agent's own copy."""
        if not session_id or (session_id == self.session_id and self.busy):
            return
        if session_id == self.session_id:
            self.new_chat()

        def finished(error: str) -> None:
            self.db.delete_chat(session_id)     # gone from the list even if the agent had lost it already
            self.emit("deleted", sessionId=session_id, error=error)
            self.refresh_sessions()

        if BACKEND == "agy":     # agy keeps its own conversations; ACP has no delete
            def run() -> None:
                agy = shutil.which("agy") or "/python/.local/bin/agy"
                try:
                    p = subprocess.run([agy, "conversations", "clean", "--yes", session_id],
                                       capture_output=True, text=True, timeout=60)
                    error = "" if p.returncode == 0 else (p.stderr or p.stdout).strip()[-300:] or f"exit {p.returncode}"
                except (OSError, subprocess.SubprocessError) as exc:
                    error = str(exc)
                finished(error)      # same as an ACP callback: off the GUI thread, signals are queued
            threading.Thread(target=run, daemon=True).start()
        else:
            self.acp.request("session/delete", {"sessionId": session_id},
                             lambda r: finished((r.get("error") or {}).get("message", "") if "error" in r else ""))

    @Slot(str)
    def send(self, text: str) -> None:
        text = text.strip()
        if not text or self.busy or not self.session_id:
            return
        if self.route_hook and self.route_hook(text):
            return
        context = self.context_hook(self.session_id, text) if self.context_hook else ""
        self._prompt(text, context)

    def prompt_from_dash(self, shown: str, text: str, context: str = "") -> bool:
        """v8: a turn the dash sends by itself (a page map, an action result). The page shows `shown`."""
        if self.busy or not self.session_id:
            return False
        self.emit("dash_turn", text=shown)
        self._prompt(text, context, dash=shown)
        return True

    def _prompt(self, text: str, context: str = "", dash: str = "") -> None:
        self.busy = True
        sid = self.session_id
        if context:   # after the text: AI Studio titles a chat from the start of its first message
            text = f"{text}\n\n{CTX_OPEN}\n{context}\n{CTX_CLOSE}"
        if dash:
            text = f"{DASH_OPEN}{dash}{DASH_CLOSE}\n{text}"
        prompt = self._with_instructions(sid, text)
        model = self.model_id
        self.db.ensure_chat(sid, cwd=WORKDIR, user=USER or "user", agent=AGENT, model=model)
        self.db.add_entry(sid, "user", USER or "user", prompt, model=model)
        self.turn = turn = {"sid": sid, "updates": [], "hold": ActionHoldback()}
        self._silence()
        if self.voice["enabled"] and self._ensure_speaker():
            turn["utt"] = self.speaker.start()
            self.speaking[turn["utt"]] = {"sid": sid, "turn": turn}
            self.emit("tts_start", utterance=turn["utt"])

        def done(resp: dict[str, Any]) -> None:
            if self.turn is turn:
                self.turn = None
            if sid == self.session_id:
                self._flush_hold(turn)
            if turn.get("utt"):
                self.speaker.finish(turn["utt"])
            self._record_reply(sid, model, turn["updates"], resp)
            if sid != self.session_id:
                return
            self.busy = False
            if "error" in resp:
                stop = "error: " + str((resp["error"] or {}).get("message", "error"))   # v8: the dash reads it
                self.emit("turn_end", stopReason="error",
                          detail=(resp["error"] or {}).get("message", "error"))
            else:
                r = resp.get("result") or {}
                stop = r.get("stopReason", "end_turn")
                self.emit("turn_end", stopReason=stop, usage=r.get("usage") or {})
            self.refresh_sessions()
            self.turnEnded.emit(sid, _reply_text(turn["updates"]), stop)

        self.acp.request("session/prompt", {
            "sessionId": sid, "prompt": [{"type": "text", "text": prompt}]}, done)

    def _record_reply(self, sid: str, model: str, updates: list[dict[str, Any]], resp: dict[str, Any]) -> None:
        """Save the assistant's side of a turn: its text, and the whole turn as JSON."""
        text = ActionHoldback.strip(_reply_text(updates))   # v8: saved without the action block (it stays in JSON)
        r = resp.get("result") or {}
        response = {"stopReason": r.get("stopReason", "error" if "error" in resp else "end_turn"),
                    "usage": r.get("usage") or {}, "updates": updates}
        if "error" in resp:
            response["error"] = (resp["error"] or {}).get("message", "error")
        if "spoken" in self.turn_spoken.get(id(updates), {}):
            response.update(self.turn_spoken.pop(id(updates)))
        name = self._model_name() if model == self.model_id else model
        try:
            self.db.add_entry(sid, "assistant", NAME or name or "assistant", text, model=model, response=response)
        except Exception:
            log.exception("could not save the reply")

    def _flush_hold(self, turn: dict[str, Any]) -> None:
        """v8: let through text held back as a possible action block that turned out not to be one."""
        rest = turn["hold"].flush()
        if not rest:
            return
        last = turn.get("last_chunk") or {"sessionUpdate": "agent_message_chunk"}
        if turn.get("utt"):
            self.speaker.feed(turn["utt"], rest)
        self.emit("update", update={**last, "content": {"type": "text", "text": rest}})

    @Slot()
    def cancel(self) -> None:
        self._silence()
        if self.session_id and self.busy:
            self._deny_pending(cancelled=True)
            self.acp.notify("session/cancel", {"sessionId": self.session_id})

    @Slot(str, str)
    def answer_permission(self, pid: str, option_id: str) -> None:
        rid = self.permissions.pop(pid, None)
        self._pending_options.pop(pid, None)
        if rid is None:
            return
        self.acp.respond(rid, {"outcome": {"outcome": "selected", "optionId": option_id}})
        self.emit("permission_done", id=pid, optionId=option_id)

    def _deny_pending(self, cancelled: bool = False) -> None:
        for pid, rid in list(self.permissions.items()):
            self.permissions.pop(pid, None)
            try:
                self.acp.respond(rid, {"outcome": {"outcome": "cancelled"}})
            except Exception:
                pass
            self.emit("permission_done", id=pid, optionId="cancelled")

    @Slot(str)
    def set_model(self, model_id: str) -> None:
        if self.session_id and any(m["id"] == model_id for m in self.models):
            self.acp.request("session/set_model", {"sessionId": self.session_id, "modelId": model_id},
                             lambda r: self._model_set(model_id, "error" not in r))

    def _model_set(self, model_id: str, ok: bool) -> None:
        if ok:
            self.model_id = model_id
        self.emit("model", model=model_id, ok=ok)

    @Slot(bool)
    def set_autonomy(self, on: bool) -> None:
        """Full autonomy: every permission request is approved without a card (Andy's choice, per desk)."""
        self.autonomy = bool(on)
        _autonomy_file().parent.mkdir(parents=True, exist_ok=True)
        _autonomy_file().write_text(json.dumps({"on": self.autonomy}))
        logging.info("Full autonomy %s", "on" if self.autonomy else "off")
        if self.autonomy:                       # cards already on screen are approved too
            for pid in list(self.permissions):
                option = self._pending_options.get(pid)
                if option:
                    self.answer_permission(pid, option)
        self.emit("autonomy", on=self.autonomy)

    @Slot(str)
    def set_mode(self, mode_id: str) -> None:
        if self.session_id and any(m["id"] == mode_id for m in self.modes):
            self.acp.request("session/set_mode", {"sessionId": self.session_id, "modeId": mode_id},
                             lambda r: self.emit("mode", mode=mode_id, ok="error" not in r))

    @Slot(str)
    def copy(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)

    @Slot(int, bool)
    def answer_action(self, aid: int, approved: bool) -> None:
        """v8: Approve / Cancel on a browser action card."""
        self.actionAnswered.emit(int(aid), bool(approved))

    @Slot(str)
    def open_panel(self, name: str) -> None:
        """v8: a dash nav tab (Files, Browser, MCP Chat, Settings) was clicked."""
        self.panelRequested.emit(name)

    @Slot(str)
    def open_link(self, url: str) -> None:
        if url.startswith(("https://", "http://")):
            QDesktopServices.openUrl(QUrl(url))

    @Slot()
    def warm_mic(self) -> None:
        threading.Thread(target=self._load_whisper, daemon=True).start()

    @Slot(str, str)
    def transcribe(self, b64: str, mime: str) -> None:
        threading.Thread(target=self._transcribe, args=(b64, mime), daemon=True).start()

    # ---- speech ------------------------------------------------------------
    def _load_whisper(self):
        with self._whisper_lock:
            if self._whisper is None:
                from faster_whisper import WhisperModel
                self._whisper = WhisperModel(WHISPER, device="cpu", compute_type="int8",
                                             local_files_only=True)
            return self._whisper

    def _transcribe(self, b64: str, mime: str) -> None:
        try:
            audio = base64.b64decode(b64)
            if len(audio) < 800:
                self.emit("transcript", text="")
                return
            samples = _decode_16k_mono(audio)
            segments, _ = self._load_whisper().transcribe(samples, beam_size=1, vad_filter=True)
            self.emit("transcript", text=" ".join(s.text.strip() for s in segments).strip())
        except Exception as exc:  # report, never crash the window
            log.exception("transcribe failed")
            self.emit("transcript", text="", error=str(exc))

    # ---- spoken replies ------------------------------------------------------
    def _ensure_speaker(self) -> bool:
        with self._speaker_lock:
            return self._make_speaker()

    def _warm_speaker(self) -> None:
        threading.Thread(target=self._ensure_speaker, daemon=True).start()

    def _make_speaker(self) -> bool:
        if self.speaker:
            return True
        mod = _voice_module()
        if mod is None:
            self.emit("tts_error", utterance=0, error="Voice engine (desk_voice) is not installed")
            return False
        try:
            self.speaker = mod.Speaker(self.voice["voice"], on_audio=self._tts_audio,
                                       on_phrase_end=self._tts_phrase_end, on_done=self._tts_done)
        except Exception as exc:   # noqa: BLE001  a missing key or package must not break the window
            log.exception("could not start the voice engine")
            self.emit("tts_error", utterance=0, error=str(exc))
            return False
        return True

    def _tts_audio(self, utt: int, phrase: int, text: str, pcm: bytes) -> None:      # speaker thread
        if _VDEBUG and getattr(self, "_vlast", None) != (utt, phrase):
            self._vlast = (utt, phrase)
            _vlog("audio", f"utt {utt} phrase {phrase}:", text[:60])
        self.emit("tts_audio", utterance=utt, phrase=phrase, text=text, rate=getattr(_voice_module(), "RATE", 24000),
                  pcm=base64.b64encode(pcm).decode("ascii"))

    def _tts_phrase_end(self, utt: int, phrase: int) -> None:
        self.emit("tts_phrase_end", utterance=utt, phrase=phrase)

    def _tts_done(self, utt: int, error: str | None) -> None:
        self.emit("tts_done", utterance=utt, error=error or "")

    def _silence(self) -> None:
        """Stop synthesis of whatever is being spoken. The page stops its own playback."""
        if self.speaker and self.speaking:
            self.speaker.cancel()
        if self.turn and self.turn.get("utt"):
            self.turn["utt"] = 0

    @Slot(int, str, bool)
    def stop_speaking(self, utt: int, spoken: str, interrupted: bool) -> None:
        """The page stopped playback (barge-in or Stop): cancel synthesis and remember what was really said."""
        _vlog("stop", "interrupted" if interrupted else "stopped", f"after {len(spoken.split())} words")
        info = self.speaking.pop(utt, None)
        if self.speaker:
            self.speaker.cancel()
        if not info or not interrupted:
            return
        turn = info["turn"]
        turn["utt"] = 0
        note = {"spoken": spoken, "interrupted": True}
        if self.turn is turn:                       # the reply is still being written: saved with it
            self.turn_spoken[id(turn["updates"])] = note
        else:                                       # already saved: add to it
            try:
                self.db.annotate_last_reply(info["sid"], **note)
            except Exception:
                log.exception("could not note the interruption")

    @Slot(str)
    def voice_debug(self, what: str) -> None:
        """Hands-free listener events from the page, shown only with GIDEON_DESK_VOICE_DEBUG=1."""
        _vlog("mic", what[:200])

    @Slot(int)
    def spoken_done(self, utt: int) -> None:
        self.speaking.pop(utt, None)

    @Slot(bool, bool, str)
    def set_voice(self, enabled: bool, handsfree: bool, voice: str) -> None:
        voice = _resolve_voice(voice.strip() or self.voice["voice"])
        if not enabled:
            self._silence()
        if self.speaker and voice != self.voice["voice"]:
            self.speaker.set_voice(voice)
        self.voice.update(enabled=enabled, handsfree=handsfree, voice=voice)
        if enabled:
            self._warm_speaker()
        self._save_voice()

    @Slot(bool, float)
    def set_echo(self, on: bool, amount: float) -> None:
        """Echo on the spoken voice (played in the page): on/off and 0.0-0.25 (the delay, in seconds)."""
        self.voice.update(echo=bool(on), echo_amount=_echo_amount(amount))
        self._save_voice()

    def _save_voice(self) -> None:
        try:
            _voice_file().parent.mkdir(parents=True, exist_ok=True)
            _voice_file().write_text(json.dumps(self.voice))
        except OSError:
            log.exception("could not save voice settings")
        self.emit("voice_settings", **self.voice, available=_voice_module() is not None)

    @Slot()
    def list_voices(self) -> None:
        def run() -> None:
            mod = _voice_module()
            try:
                voices = mod.list_voices("us") if mod else []
                self.emit("voices", voices=voices, current=self.voice["voice"])
            except Exception as exc:   # noqa: BLE001
                self.emit("voices", voices=[], current=self.voice["voice"], error=str(exc))
        threading.Thread(target=run, daemon=True).start()

    def shutdown(self) -> None:
        self._deny_pending()
        if self.speaker:
            try:
                self.speaker.close()
            except Exception:
                log.exception("speaker close failed")
        self.acp.close()


_VOICE_MOD: list[Any] = []

# v8: blocks put in front of a prompt; the page hides them in the chat (app.js HIDDEN_RE) like the instruction sets
CTX_OPEN, CTX_CLOSE = "⟦dash-context⟧", "⟦/dash-context⟧"     # staged files, the Browser tab, action notes
DASH_OPEN, DASH_CLOSE = "⟦dash-turn⟧", "⟦/dash-turn⟧"         # a turn the dash sent: the page shows its label


def _reply_text(updates: list[dict[str, Any]]) -> str:
    return "".join((u.get("content") or {}).get("text", "") for u in updates
                   if u.get("sessionUpdate") == "agent_message_chunk")


class ActionHoldback:
    """v8: streamed reply text with a browser action block held back, so it is neither shown nor spoken.

    The block starts at [[browser-action]] or at a bare {"op": (the model sometimes drops the marker). Text that
    could be the start of one is kept until the next chunk shows it is not; after a block starts nothing more
    is let through (the block must end the reply). The dash parses the whole reply at turn end."""

    START = re.compile(r'\[\[browser-action\]\]|\{\s*"op"\s*:')
    MARKERS = ("[[browser-action]]", '{"op":')

    def __init__(self) -> None:
        self.buf = ""
        self.blocked = False

    def feed(self, chunk: str) -> str:
        if self.blocked:
            return ""
        self.buf += chunk
        m = self.START.search(self.buf)
        if m:
            out, self.buf, self.blocked = self.buf[:m.start()], "", True
            return out
        keep = 0                     # the longest tail that could still grow into a marker
        flat = self.buf
        for marker in self.MARKERS:
            for n in range(min(len(marker), len(flat)), 0, -1):
                tail = flat[-n:]
                squeezed = re.sub(r"\s+", "", tail)
                if marker.startswith(squeezed) and squeezed and (tail[0] in "[{"):
                    keep = max(keep, n)
                    break
        out, self.buf = (flat[:-keep], flat[-keep:]) if keep else (flat, "")
        return out

    def flush(self) -> str:
        out, self.buf = ("" if self.blocked else self.buf), ""
        return out

    @classmethod
    def strip(cls, text: str) -> str:
        m = cls.START.search(text or "")
        return (text[:m.start()].rstrip() if m else text or "")


def _autonomy_file() -> Path:
    return STATE / f"{BACKEND}-autonomy.json"


def _echo_amount(value: Any) -> float:
    try:
        return round(min(max(float(value), 0.0), 0.25), 3)
    except (TypeError, ValueError):
        return 0.0


def _load_autonomy() -> bool:
    try:
        return bool(json.loads(_autonomy_file().read_text()).get("on"))
    except (OSError, ValueError, AttributeError):
        return False


def _allow_option(options: list[dict[str, Any]]) -> str | None:
    """The option that approves this one call: allow_once first, so nothing is remembered for later."""
    for kind in ("allow_once", "allow_always"):
        for o in options:
            if o.get("kind") == kind and o.get("optionId"):
                return o["optionId"]
    return None


_VDEBUG = bool(os.environ.get("GIDEON_DESK_VOICE_DEBUG"))


def _vlog(*what: Any) -> None:
    if _VDEBUG:
        print(f"[voice {time.monotonic():.3f}]", *what, file=sys.stderr, flush=True)


def _resolve_voice(voice: str) -> str:
    """The voice the engine will use for this name (desk_voice.ENGINE picks Pocket TTS or Google)."""
    mod = _voice_module()
    return mod.resolve_voice(voice) if mod and hasattr(mod, "resolve_voice") else voice


def _voice_module():
    """desk_voice (Stephen's TTS engine), or None when it is missing or broken."""
    if not _VOICE_MOD:
        try:
            import desk_voice
            _VOICE_MOD.append(desk_voice)
        except Exception:   # noqa: BLE001
            log.exception("desk_voice unavailable")
            _VOICE_MOD.append(None)
    return _VOICE_MOD[0]


def _decode_16k_mono(data: bytes):
    """Recorded audio to float32 mono 16 kHz for Whisper.

    Decodes with PyAV directly: faster-whisper 1.2.1's decode_audio passes metadata_errors=,
    which PyAV 19 removed."""
    import av
    import numpy as np
    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
    chunks = []
    with av.open(io.BytesIO(data), mode="r") as container:
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):   # flush
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


_PINNED: list[Any] = []


def pin_vulkan_libraries(driver_files: str) -> None:
    """Keep the Vulkan driver and implicit layer libraries loaded for the whole run.

    Chromium's GPU thread and Qt's render thread both start Vulkan at once. The
    loader opens each driver to list its extensions and closes it again, so one
    thread can unload the driver while the other is calling into it: a segfault
    in terminator_EnumerateInstanceExtensionProperties. Holding our own dlopen
    reference means the loader's close never really unloads anything.
    """
    import ctypes
    import glob
    manifests = [f for f in driver_files.split(":") if f] or glob.glob("/usr/share/vulkan/icd.d/*.json")
    manifests += glob.glob("/usr/share/vulkan/implicit_layer.d/*.json") + glob.glob("/etc/vulkan/implicit_layer.d/*.json")
    libs = ["libvulkan.so.1"]
    for path in manifests:
        try:
            data = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            continue
        for entry in [data.get("ICD") or {}, data.get("layer") or {}, *(data.get("layers") or [])]:
            if entry.get("library_path"):
                libs.append(entry["library_path"])
    for lib in dict.fromkeys(libs):
        try:
            _PINNED.append(ctypes.CDLL(lib, mode=os.RTLD_NOW | os.RTLD_LOCAL))
        except OSError as exc:
            log.debug("could not pin %s: %s", lib, exc)


class Children:
    """The processes this app runs besides the window: started with it, stopped with it.

    The app is a child subreaper, so anything a child starts in its own session (agy does) still belongs to this
    process tree when its parent exits, and close() finds and stops it."""

    PR_SET_PDEATHSIG, PR_SET_CHILD_SUBREAPER = 1, 36

    def __init__(self) -> None:
        import ctypes
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.libc.prctl(self.PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
        self.hub: subprocess.Popen | None = None

    def _die_with_parent(self) -> None:   # runs in the child between fork and exec
        self.libc.prctl(self.PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)

    def start_hub(self, spec: dict[str, Any], backend: str) -> None:
        logfile = STATE / f"{backend}-hub.log"
        logfile.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(logfile, "a") as out:
            out.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} started by the desk app ---\n")
            out.flush()
            self.hub = subprocess.Popen(spec["command"], cwd=spec["cwd"], stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT, preexec_fn=self._die_with_parent)
        log.info("hub agent started (pid %s), log %s", self.hub.pid, logfile)

    def close(self) -> None:
        """Stop the hub agent politely (it closes its hub session), then everything else that is left."""
        import psutil
        if self.hub and self.hub.poll() is None:
            self.hub.terminate()
            try:
                self.hub.wait(timeout=8)
            except subprocess.TimeoutExpired:
                log.warning("hub agent did not stop in 8 s")
        me = psutil.Process()
        left = me.children(recursive=True)
        for p in left:
            try:
                p.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs(left, timeout=3)
        for p in alive:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(alive, timeout=2)
        if left:
            log.info("stopped %d child process(es)", len(left))



def configure(backend: str, name: str = "", user: str = "") -> dict[str, Any]:
    """Set the module's settings for one back end (bin/v8_dashboard calls this before making the Bridge)."""
    global MODEL, AGENT, BACKEND, NAME, USER, INSTR
    spec = BACKENDS[backend]
    BACKEND, NAME = backend, name.strip()
    USER = (user or USER).strip()
    INSTR = STATE / f"{backend}-instructions.json"
    MODEL = spec["model"]
    AGENT = NAME or spec["name"]
    return spec
