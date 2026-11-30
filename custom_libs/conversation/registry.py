"""
SessionRegistry: one ConversationSession per session_id per broker process (design §3 quid 7E5A1C000018).

Opens (one live conversation per persona + device, contract D1), resumes from the store after a restart,
unloads idle sessions from memory (they stay in the store), applies retention, and closes. Lock order is
always registry, then session, and no session lock is held while the registry lock is taken.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from .assembler import PromptAssembler
from .embeddings import MemoryIndexer
from .gateway import IInferenceGateway
from .model import ConversationError, SessionConfig, SessionRecord, new_id
from .session import ConversationSession
from .store import IConversationStore

HOUSEKEEPING_EVERY_S = 60.0
RETENTION_EVERY_S = 600.0       # contract §4.4: archive expired entries every 10 minutes


class SessionRegistry:
    def __init__(self, store: IConversationStore, gateway: IInferenceGateway,
                 config_for: Callable[[str, str], SessionConfig],
                 assembler: Optional[PromptAssembler] = None, indexer: Optional[MemoryIndexer] = None,
                 clock: Callable[[], float] = time.time):
        self.store, self.gateway, self.config_for = store, gateway, config_for
        self.assembler = assembler or PromptAssembler()
        self.indexer = indexer
        self.clock = clock
        self.client_gone: Optional[Callable[[], bool]] = None    # set by the transport (service.py)
        self._lock = threading.Lock()
        self._sessions: dict[str, ConversationSession] = {}
        self._last_housekeeping = clock()
        self._last_retention = clock()

    # ------------------------------------------------------------------ helpers
    def _build(self, record: SessionRecord) -> ConversationSession:
        entries = self.store.load_entries(record.session_id)   # replies cut off by a crash come back FAILED
        session = ConversationSession(record, self.store, self.gateway, self.assembler, self.indexer,
                                      entries, self.store.max_seq(record.session_id), self.clock,
                                      client_gone=self.client_gone)
        session.apply_retention()
        return session

    def _load(self, session_id: str) -> ConversationSession:
        record = self.store.load_session(session_id)
        if record.closed_at:
            raise ConversationError("SessionClosed", session_id)
        return self._build(record)

    # ------------------------------------------------------------------ API
    def open(self, persona_id: str, client_id: str, overrides: Optional[dict] = None) -> tuple[ConversationSession, bool]:
        """The live session for (persona_id, client_id), resumed if one exists, else a new one."""
        self.housekeeping()
        persona_id, client_id = str(persona_id or "default"), str(client_id or "default")
        with self._lock:
            for s in self._sessions.values():
                if s.record.persona_id == persona_id and s.record.client_id == client_id and not s.closed:
                    s.update_config(overrides)
                    return s, True
            sid = self.store.find_open_session(persona_id, client_id)
            if sid:
                session = self._load(sid)
                session.update_config(overrides)      # the client's current persona and settings win
                self._sessions[sid] = session
                return session, True
            config = self.config_for(persona_id, client_id).merged(overrides)
            config.persona_id, config.client_id = persona_id, client_id
            record = SessionRecord(session_id=new_id(), persona_id=persona_id, client_id=client_id,
                                   config=config, created_at=self.clock())
            self.store.create_session(record)
            session = self._build(record)
            self._sessions[record.session_id] = session
            return session, False

    def get(self, session_id: str) -> ConversationSession:
        self.housekeeping()
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                session = self._load(str(session_id))
                self._sessions[session_id] = session
        if session.closed:
            raise ConversationError("SessionClosed", session_id)
        session.last_used = self.clock()
        return session

    def close(self, session_id: str) -> None:
        session = self.get(session_id)
        session.close()
        with self._lock:
            self._sessions.pop(session_id, None)
        if self.indexer:
            self.indexer.index.drop_session(session_id)

    def loaded(self) -> list[ConversationSession]:
        with self._lock:
            return list(self._sessions.values())

    def housekeeping(self, force: bool = False) -> dict:
        """Unloads idle sessions and applies retention. Cheap; runs at most once a minute unless forced."""
        now = self.clock()
        if not force and now - self._last_housekeeping < HOUSEKEEPING_EVERY_S:
            return {}
        self._last_housekeeping = now
        do_retention = force or now - self._last_retention >= RETENTION_EVERY_S
        if do_retention:
            self._last_retention = now
        unloaded, archived = [], 0
        with self._lock:
            sessions = list(self._sessions.items())
        for sid, s in sessions:
            st = s.status()
            busy = st["speaking"] or st["perceiving"] or st["inflight_turns"]
            if do_retention:
                archived += s.apply_retention()
            if not busy and now - s.last_used > s.config.idle_timeout_s:
                with self._lock:
                    self._sessions.pop(sid, None)
                unloaded.append(sid)
        return {"unloaded": unloaded, "archived": archived}
