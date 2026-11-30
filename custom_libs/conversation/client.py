"""
ConversationClient: what a UI needs to use the broker's conversation service (contract §3). No Qt here.

    conv = ConversationClient(conversation_uri("PYRO:void@zeus:3080"), client_id="thinkpad-v6",
                              persona=lambda: json.load(open(path)), options={"assistant_name": "alba"})
    for sentence in conv.sentences("hello", speaker="Andy"):
        tts.speak(sentence)

The broker owns the history; this holds only the session id. Every call opens its own Pyro5 proxy, so any
thread may call it. A session the broker no longer has (closed, or its store was reset) is reopened once.

The persona file stays the source of truth: `persona` is read before every speaking turn and camera call,
and what changed is sent first (trait values alone as set_traits, anything else as set_instructions), so
the model knows about an edit before it answers.
"""

from __future__ import annotations

import copy
import sys
import threading
from typing import Any, Callable, Iterator, Optional

import Pyro5.api

from .model import embedded_traits, with_traits

REOPEN_CODES = ("[SessionNotFound]", "[SessionClosed]")


def conversation_uri(gemma_uri: str) -> str:
    """PYRO:void@host:3080 -> PYRO:conversation@host:3080 (same daemon, contract D5)."""
    head, sep, location = str(gemma_uri).strip().partition("@")
    if not sep or not head.upper().startswith("PYRO:"):
        raise ValueError(f"not a PYRO:<object>@<host>:<port> URI: {gemma_uri!r}")
    return f"PYRO:conversation@{location}"


class ConversationClient:
    def __init__(self, uri: str, client_id: str, persona: Optional[Callable[[], Any]] = None,
                 options: Optional[dict] = None, persona_id: str = "default", timeout: float = 300.0):
        self.uri, self.client_id, self.persona_id = uri, client_id, persona_id
        self.persona, self.options, self.timeout = persona, dict(options or {}), timeout
        self._lock = threading.RLock()
        self._session_id: Optional[str] = None
        self._sent_persona: Any = None
        self._turn: Optional[tuple[str, str]] = None        # (session, turn) of the latest reply, for interrupt()
        self.resumed = False

    # ------------------------------------------------------------------ plumbing
    def _proxy(self):
        p = Pyro5.api.Proxy(self.uri)
        p._pyroTimeout = self.timeout
        return p

    def _read_persona(self) -> Any:
        """The current persona, or None to keep the last good one (e.g. the file is being edited by hand)."""
        if self.persona is None:
            return None
        try:
            return copy.deepcopy(self.persona())
        except (OSError, ValueError) as e:
            print(f"[conversation] persona not readable, keeping the last one: {type(e).__name__}: {e}", file=sys.stderr)
            return None

    def open(self) -> str:
        with self._lock:
            if self._session_id is None:
                persona, options = self._read_persona(), dict(self.options)
                if persona is not None:
                    options.update(instructions=persona, traits={})
                with self._proxy() as p:
                    r = p.open_session(self.persona_id, self.client_id, options)
                self._session_id, self.resumed, self._sent_persona = r["session_id"], bool(r["resumed"]), persona
            return self._session_id

    def _forget(self, session_id: str) -> None:
        with self._lock:
            if self._session_id == session_id:
                self._session_id = None

    def _call(self, method: str, *args, **kwargs):
        for attempt in (1, 2):
            sid = self.open()
            try:
                with self._proxy() as p:
                    return getattr(p, method)(sid, *args, **kwargs)
            except RuntimeError as e:
                if attempt == 1 and str(e).startswith(REOPEN_CODES):
                    self._forget(sid)
                    continue
                raise

    def sync_persona(self) -> str:
        """Sends what changed in the persona since the last call. Returns "", "traits" or "instructions"."""
        with self._lock:
            self.open()
            now, sent = self._read_persona(), self._sent_persona
            if now is None or now == sent:
                return ""
            traits = embedded_traits(now)
            if sent is not None and traits is not None and embedded_traits(sent) is not None \
                    and with_traits(sent, traits) == now:
                self._call("set_traits", dict(traits))
                kind = "traits"
            else:
                self._call("set_instructions", now)
                kind = "instructions"
            self._sent_persona = now
            return kind

    # ------------------------------------------------------------------ speaking
    def sentences(self, text: str, speaker: str = "", options: Optional[dict] = None) -> Iterator[str]:
        """One turn: yields sentences for TTS. Closing the iterator early keeps only what was generated so
        far. Raises RuntimeError("[Code] message") if the turn fails."""
        self._turn = None
        self.sync_persona()
        for attempt in (1, 2):
            sid, retry, spoke = self.open(), False, False
            with self._proxy() as p:
                events = None
                try:
                    events = p.submit_text(sid, text, speaker, dict(options or {}))
                    for ev in events:
                        if ev["type"] == "turn_started":
                            self._turn = (sid, ev["turn_id"])
                        elif ev["type"] == "sentence":
                            spoke = True
                            yield ev["text"]
                        elif ev["type"] == "error":
                            if attempt == 1 and not spoke and f"[{ev['code']}]" in REOPEN_CODES:
                                retry = True
                                break
                            msg = str(ev["message"])
                            raise RuntimeError(msg if msg.startswith("[") else f"[{ev['code']}] {msg}")
                except RuntimeError as e:
                    if attempt == 1 and not spoke and str(e).startswith(REOPEN_CODES):
                        retry = True
                    else:
                        raise
                finally:
                    if events is not None:
                        events.close()      # stopping early must end the turn now, not at Pyro5's linger timeout
            if not retry:
                return
            self._forget(sid)

    def interrupt(self, spoken_text: str = "") -> Optional[dict]:
        """Barge-in, from any thread: ends the latest reply and keeps only the beginning that was spoken, also when
        the model had finished writing it. Returns the reply's entry, or None if there is nothing to interrupt."""
        turn = self._turn
        if turn is None:
            return None
        try:
            with self._proxy() as p:
                return p.interrupt(turn[0], turn[1], spoken_text)["entry"]
        except RuntimeError as e:
            if str(e).startswith(("[TurnNotFound]", *REOPEN_CODES)):        # the broker restarted, or was erased
                return None
            raise

    # ------------------------------------------------------------------ what the model should know
    def video(self, motion_jpeg: bytes, present: Optional[list] = None, options: Optional[dict] = None) -> dict:
        self.sync_persona()
        return self._call("submit_video", motion_jpeg, {"present": list(present)} if present else {}, options or {})

    def image(self, data: bytes, prompt: str, speaker: str = "", options: Optional[dict] = None) -> dict:
        return self._call("submit_image", data, prompt, {**(options or {}), "speaker": speaker})

    def document(self, filename: str, text: str, speaker: str = "", options: Optional[dict] = None) -> dict:
        return self._call("submit_document", filename, text, {**(options or {}), "speaker": speaker})

    def event(self, text: str, actor: str = "system", kind: str = "NOTICE", modality: str = "SYSTEM",
              meta: Optional[dict] = None) -> dict:
        return self._call("add_event", kind, modality, actor, text, meta or {})

    # ------------------------------------------------------------------ reading and control
    def history(self, since_seq: int = 0, limit: int = 200) -> list:
        return self._call("get_history", since_seq, limit)

    def clear(self) -> int:
        return self._call("clear_session")["cleared"]

    def status(self) -> dict:
        return self._call("get_session_status")
