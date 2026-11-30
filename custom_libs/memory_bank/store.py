"""
PostgresConversationStore: conversation.store.IConversationStore over the memory schema.

The model that made an entry comes from entry.meta["model"] (set by the session, see conversation/session.py)
and is stored as entries.model_id; meta keeps the name too, so nothing depends on this store.

Every write is an op (a JSON-ready dict) that is safe to apply twice. With a writer (writer.AsyncWriter) ops are
handed off and the caller doesn't wait; reads first wait for what was handed off. Without one they run at once.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from psycopg.types.json import Jsonb

from conversation.model import ConversationError, EntryStatus, SessionConfig, SessionRecord, TimelineEntry

from .db import Database, clean
from .provenance import ModelRegistry
from .writer import AsyncWriter

ENTRY_COLUMNS = ("entry_id", "session_id", "seq", "kind", "modality", "actor", "text", "status", "observed_at",
                 "committed_at", "turn_id", "context_upto_seq", "token_count", "meta")
_SELECT = "SELECT " + ", ".join(ENTRY_COLUMNS) + " FROM memory.entries "


def to_entry(row: dict) -> TimelineEntry:
    return TimelineEntry.from_dict({k: row[k] for k in ENTRY_COLUMNS})


class PostgresConversationStore:
    def __init__(self, db: Database, models: Optional[ModelRegistry] = None, read_timeout: float = 10.0):
        self.db, self.models, self.read_timeout = db, models or ModelRegistry(), read_timeout
        self.current_model: Optional[Callable[[], str]] = None      # the model in use, for new sessions (set by the broker)
        self.writer: Optional[AsyncWriter] = None
        self._lock = threading.Lock()
        self._live: dict[str, dict[str, tuple[int, bool, float]]] = {}      # session -> entry -> (seq, final, committed_at)
        self._unsaved: dict[str, int] = {}                                  # key -> writes not confirmed yet
        self._waiting: dict[str, list[Callable[[Optional[Exception]], None]]] = {}

    # --- handing writes off --------------------------------------------------------
    @staticmethod
    def _key(op: dict) -> str:
        return op.get("entry_id") or "session:" + op["session_id"]

    def _write(self, op: dict) -> None:
        if self.writer is None:
            with self.db.tx() as c:
                self.apply(c, op)
            return
        key = self._key(op)
        with self._lock:
            self._unsaved[key] = self._unsaved.get(key, 0) + 1
        try:
            self.writer.submit(op, self._saved)
        except BaseException as e:
            self._saved(op, e)
            raise

    def _saved(self, op: dict, error: Optional[BaseException]) -> None:
        """The writer's callback: the database confirmed (or refused) a write."""
        key = self._key(op)
        with self._lock:
            left = self._unsaved.get(key, 1) - 1
            if left > 0:
                self._unsaved[key] = left
                return
            self._unsaved.pop(key, None)
            callbacks = self._waiting.pop(key, [])
        for f in callbacks:
            f(error)

    def after_saved(self, key: str, f: Callable[[Optional[Exception]], None]) -> None:
        """Calls f(error) once everything written so far for an entry id (or "session:<id>") is in the database."""
        with self._lock:
            if self._unsaved.get(key):
                self._waiting.setdefault(key, []).append(f)
                return
        f(None)

    def _settle(self) -> None:
        if self.writer is not None and not self.writer.flush(self.read_timeout):
            raise ConversationError("StoreUnavailable", f"the database has not caught up: {self.writer.status()}")

    def apply(self, c, op: dict) -> None:
        """One op on an open transaction. Safe to repeat: the writer may send an op again after a crash."""
        kind = op["op"]
        if kind == "session":
            c.execute("INSERT INTO memory.sessions (session_id, persona_id, client_id, config, created_at, closed_at, model_id) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (session_id) DO NOTHING",
                      (op["session_id"], clean(op["persona_id"]), clean(op["client_id"]), Jsonb(clean(op["config"])),
                       op["created_at"], op["closed_at"], self.models.id_for(c, op.get("model"))))
        elif kind in ("config", "close"):
            column, value = ("config", Jsonb(clean(op["config"]))) if kind == "config" else ("closed_at", op["closed_at"])
            if c.execute(f"UPDATE memory.sessions SET {column} = %s WHERE session_id = %s", (value, op["session_id"])).rowcount == 0:
                raise LookupError(f"no session {op['session_id']}")
        elif kind == "append":
            row = {k: clean(op["entry"][k]) for k in ENTRY_COLUMNS}
            row["meta"] = Jsonb(row["meta"])
            row["model_id"] = self.models.id_for(c, (op["entry"].get("meta") or {}).get("model"))
            cols = (*ENTRY_COLUMNS, "model_id")
            c.execute(f"INSERT INTO memory.entries ({', '.join(cols)}) VALUES ({', '.join(f'%({k})s' for k in cols)}) "
                      "ON CONFLICT (entry_id) DO NOTHING", row)
        elif kind == "status":
            c.execute("UPDATE memory.entries SET status = %s, text = %s, committed_at = %s, meta = meta || %s, "
                      "model_id = coalesce(%s, model_id) WHERE entry_id = %s AND session_id = %s",
                      (op["status"], clean(op["text"]), op["committed_at"], Jsonb(clean(op["meta"])),
                       self.models.id_for(c, op["meta"].get("model")), op["entry_id"], op["session_id"]))
        elif kind == "archive":
            c.execute("UPDATE memory.entries SET archived_at = %s, archive_reason = 'retention' WHERE session_id = %s "
                      "AND archived_at IS NULL AND status <> 'PENDING' AND committed_at < %s", (op["at"], op["session_id"], op["before"]))
        elif kind == "clear":       # up to a seq: repeated later, it must not erase what came after
            c.execute("UPDATE memory.entries SET archived_at = %s, archive_reason = 'cleared' "
                      "WHERE session_id = %s AND archived_at IS NULL AND seq <= %s", (op["at"], op["session_id"], op["upto_seq"]))
            c.execute("UPDATE memory.entries SET archive_reason = 'cleared' "
                      "WHERE session_id = %s AND archive_reason = 'retention' AND seq <= %s", (op["session_id"], op["upto_seq"]))
        elif kind == "revisit":     # interrupted speech of another conversation was said after all (or taken back)
            c.execute("UPDATE memory.entries SET meta = meta || %s WHERE entry_id = %s AND session_id = %s",
                      (Jsonb(clean(op["meta"])), op["entry_id"], op["session_id"]))
        else:
            raise ValueError(f"unknown op {kind!r}")

    # --- sessions ----------------------------------------------------------------
    def create_session(self, record: SessionRecord, model: Optional[str] = None) -> None:
        if model is None and self.current_model is not None:
            model = self.current_model()
        self._write({"op": "session", **record.to_dict(), "model": model})

    @staticmethod
    def _record(row: dict) -> SessionRecord:
        return SessionRecord(row["session_id"], row["persona_id"], row["client_id"],
                             SessionConfig.from_dict(row["config"]), row["created_at"], row["closed_at"])

    def load_session(self, session_id: str) -> SessionRecord:
        self._settle()
        with self.db.tx() as c:
            row = c.execute("SELECT * FROM memory.sessions WHERE session_id = %s", (session_id,)).fetchone()
        if row is None:
            raise ConversationError("SessionNotFound", session_id)
        return self._record(row)

    def find_open_session(self, persona_id: str, client_id: str) -> Optional[str]:
        self._settle()
        with self.db.tx() as c:
            row = c.execute("SELECT session_id FROM memory.sessions WHERE persona_id = %s AND client_id = %s AND closed_at = 0 "
                            "ORDER BY created_at DESC LIMIT 1", (persona_id, client_id)).fetchone()
        return row["session_id"] if row else None

    def update_config(self, session_id: str, config: SessionConfig) -> None:
        self._write({"op": "config", "session_id": session_id, "config": config.to_dict()})

    def close_session(self, session_id: str, closed_at: float) -> None:
        self._write({"op": "close", "session_id": session_id, "closed_at": closed_at})

    def list_sessions(self) -> list[SessionRecord]:
        self._settle()
        with self.db.tx() as c:
            return [self._record(r) for r in c.execute("SELECT * FROM memory.sessions ORDER BY created_at").fetchall()]

    # --- entries -----------------------------------------------------------------
    def append(self, entry: TimelineEntry) -> None:
        self._write({"op": "append", "session_id": entry.session_id, "entry_id": entry.entry_id, "entry": entry.to_dict()})
        with self._lock:
            self._live.setdefault(entry.session_id, {})[entry.entry_id] = (entry.seq, entry.is_final, entry.committed_at)

    def update_status(self, session_id, entry_id, status, text, committed_at, meta=None) -> None:
        status = EntryStatus(status)
        self._write({"op": "status", "session_id": session_id, "entry_id": entry_id, "status": status.value, "text": text,
                     "committed_at": committed_at, "meta": dict(meta or {})})
        with self._lock:
            known = self._live.get(session_id, {})
            if entry_id in known:
                known[entry_id] = (known[entry_id][0], status is not EntryStatus.PENDING, committed_at)

    def mark_revisited(self, session_id: str, entry_id: str, meta: dict) -> None:
        self._write({"op": "revisit", "session_id": session_id, "entry_id": entry_id, "meta": dict(meta)})

    def load_entries(self, session_id: str) -> list[TimelineEntry]:
        self._settle()
        with self.db.tx() as c:
            c.execute("UPDATE memory.entries SET status = 'FAILED', committed_at = %s, meta = meta || '{\"failed_on_load\": true}' "
                      "WHERE session_id = %s AND status = 'PENDING' AND archived_at IS NULL", (time.time(), session_id))
            rows = c.execute(_SELECT + "WHERE session_id = %s AND archived_at IS NULL ORDER BY seq", (session_id,)).fetchall()
        entries = [to_entry(r) for r in rows]
        with self._lock:
            self._live[session_id] = {e.entry_id: (e.seq, e.is_final, e.committed_at) for e in entries}
        return entries

    def max_seq(self, session_id: str) -> int:
        self._settle()
        with self.db.tx() as c:
            return c.execute("SELECT coalesce(max(seq), 0) AS n FROM memory.entries WHERE session_id = %s",
                             (session_id,)).fetchone()["n"]

    def archive_before(self, session_id: str, before: float) -> int:
        with self._lock:
            live = self._live.get(session_id, {})
            old = [i for i, (_, final, at) in live.items() if final and at < before]
        if old:
            self._write({"op": "archive", "session_id": session_id, "before": before, "at": time.time()})
            with self._lock:
                for i in old:
                    live.pop(i, None)
        return len(old)

    def clear(self, session_id: str) -> int:
        """"Erase chat history": out of prompts, and never recalled again, including what retention had archived
        before. The rows stay; MemoryBank.forget_session deletes them for good."""
        with self._lock:
            live = dict(self._live.get(session_id, {}))
        upto = max((seq for seq, _, _ in live.values()), default=0) or self.max_seq(session_id)
        self._write({"op": "clear", "session_id": session_id, "upto_seq": upto, "at": time.time()})
        with self._lock:
            for i in live:
                self._live.get(session_id, {}).pop(i, None)
        return len(live)
