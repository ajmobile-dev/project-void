"""
Durable storage for conversations (design §6.4, contract §4.4-4.5).

IConversationStore is the seam for the database: the session talks only to this interface. Today:
  InMemoryConversationStore   tests, and the reference behaviour
  JsonlConversationStore      one append-only, fsynced log per session (the default on the broker)
Later: a PostgresConversationStore implementing the same methods over custom_libs/conversation/schema.sql
(chat_sessions, chat_history, chat_embeddings). Each method below maps to one or two SQL statements; the
docstrings say which.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Optional, Protocol

from .model import ConversationError, EntryStatus, SessionConfig, SessionRecord, TimelineEntry


class IConversationStore(Protocol):
    def create_session(self, record: SessionRecord) -> None:
        """INSERT INTO chat_sessions."""

    def load_session(self, session_id: str) -> SessionRecord:
        """SELECT ... FROM chat_sessions WHERE session_id = $1. Raises [SessionNotFound]."""

    def find_open_session(self, persona_id: str, client_id: str) -> Optional[str]:
        """Newest session for (persona_id, client_id) with closed_at = 0, or None (contract D1)."""

    def update_config(self, session_id: str, config: SessionConfig) -> None:
        """UPDATE chat_sessions SET config = $2."""

    def close_session(self, session_id: str, closed_at: float) -> None:
        """UPDATE chat_sessions SET closed_at = $2."""

    def append(self, entry: TimelineEntry) -> None:
        """INSERT INTO chat_history. Durable when it returns."""

    def update_status(self, session_id: str, entry_id: str, status: EntryStatus, text: str,
                      committed_at: float, meta: Optional[dict] = None) -> None:
        """UPDATE chat_history SET status, text, committed_at, meta WHERE entry_id. Durable when it returns."""

    def load_entries(self, session_id: str) -> list[TimelineEntry]:
        """SELECT ... WHERE session_id ORDER BY seq. PENDING entries come back FAILED (the broker died mid-turn)."""

    def max_seq(self, session_id: str) -> int:
        """Highest seq ever assigned in the session, archived entries included, so numbering never restarts.
        SQL: SELECT coalesce(max(seq), 0) FROM chat_history WHERE session_id (archived rows are kept, flagged)."""

    def archive_before(self, session_id: str, before: float) -> int:
        """Moves final entries with committed_at < before out of the active history (retention, contract D2)."""

    def clear(self, session_id: str) -> int:
        """DELETE FROM chat_history WHERE session_id (moved to the archive in the JSONL store)."""

    def list_sessions(self) -> list[SessionRecord]:
        """SELECT ... FROM chat_sessions."""


def _fail_pending(entries: list[TimelineEntry], now: float) -> list[TimelineEntry]:
    out = []
    for e in entries:
        if e.status is EntryStatus.PENDING:
            d = e.to_dict()
            e = TimelineEntry.from_dict({**d, "status": EntryStatus.FAILED.value, "committed_at": now,
                                         "meta": {**d.get("meta", {}), "failed_on_load": True}})
        out.append(e)
    return out


# =============================================================================
# In memory
# =============================================================================

class InMemoryConversationStore:
    def __init__(self):
        self._lock = threading.RLock()
        self._sessions: dict[str, SessionRecord] = {}
        self._entries: dict[str, dict[str, TimelineEntry]] = {}
        self.archived: dict[str, list[TimelineEntry]] = {}

    def create_session(self, record: SessionRecord) -> None:
        with self._lock:
            self._sessions[record.session_id] = SessionRecord.from_dict(record.to_dict())
            self._entries.setdefault(record.session_id, {})

    def load_session(self, session_id: str) -> SessionRecord:
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None:
                raise ConversationError("SessionNotFound", session_id)
            return SessionRecord.from_dict(rec.to_dict())

    def find_open_session(self, persona_id: str, client_id: str) -> Optional[str]:
        with self._lock:
            live = [r for r in self._sessions.values()
                    if r.persona_id == persona_id and r.client_id == client_id and not r.closed_at]
            return max(live, key=lambda r: r.created_at).session_id if live else None

    def update_config(self, session_id: str, config: SessionConfig) -> None:
        with self._lock:
            self.load_session(session_id)
            self._sessions[session_id].config = SessionConfig.from_dict(config.to_dict())

    def close_session(self, session_id: str, closed_at: float) -> None:
        with self._lock:
            self.load_session(session_id)
            self._sessions[session_id].closed_at = closed_at

    def append(self, entry: TimelineEntry) -> None:
        with self._lock:
            self._entries.setdefault(entry.session_id, {})[entry.entry_id] = TimelineEntry.from_dict(entry.to_dict())

    def update_status(self, session_id, entry_id, status, text, committed_at, meta=None) -> None:
        with self._lock:
            e = self._entries.get(session_id, {}).get(entry_id)
            if e is None:
                return
            e.status, e.text, e.committed_at = EntryStatus(status), text, committed_at
            if meta:
                e.meta.update(meta)

    def load_entries(self, session_id: str) -> list[TimelineEntry]:
        with self._lock:
            entries = [TimelineEntry.from_dict(e.to_dict()) for e in self._entries.get(session_id, {}).values()]
            out = _fail_pending(sorted(entries, key=lambda e: e.seq), time.time())
            for e in out:
                if e.meta.get("failed_on_load") and self._entries[session_id][e.entry_id].status is EntryStatus.PENDING:
                    self.update_status(session_id, e.entry_id, e.status, e.text, e.committed_at, {"failed_on_load": True})
            return out

    def max_seq(self, session_id: str) -> int:
        with self._lock:
            seqs = [e.seq for e in self._entries.get(session_id, {}).values()]
            seqs += [e.seq for e in self.archived.get(session_id, [])]
            return max(seqs, default=0)

    def archive_before(self, session_id: str, before: float) -> int:
        with self._lock:
            bucket = self._entries.get(session_id, {})
            old = [e for e in bucket.values() if e.is_final and e.committed_at < before]
            for e in old:
                del bucket[e.entry_id]
            self.archived.setdefault(session_id, []).extend(old)
            return len(old)

    def clear(self, session_id: str) -> int:
        with self._lock:
            bucket = self._entries.get(session_id, {})
            n = len(bucket)
            self.archived.setdefault(session_id, []).extend(bucket.values())
            bucket.clear()
            return n

    def list_sessions(self) -> list[SessionRecord]:
        with self._lock:
            return [SessionRecord.from_dict(r.to_dict()) for r in self._sessions.values()]


# =============================================================================
# JSONL (the broker default until PostgreSQL)
# =============================================================================

class JsonlConversationStore:
    """
    <dir>/<session_id>.jsonl, one JSON operation per line, flushed and fsynced:
        {"op": "session", "record": {...}}          first line
        {"op": "config", "config": {...}}
        {"op": "close", "closed_at": ...}
        {"op": "append", "entry": {...}}
        {"op": "status", "entry_id", "status", "text", "committed_at", "meta"}
    Replay rebuilds the state; a half-written last line is skipped with a warning. Retention and
    clear() move entries to <session_id>.archive.jsonl and rewrite the active log atomically, so
    nothing is deleted.
    """

    def __init__(self, directory: str | os.PathLike):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # --- files ---------------------------------------------------------------
    def _path(self, session_id: str) -> Path:
        if not session_id or not all(c.isalnum() or c in "-_" for c in session_id):
            raise ConversationError("SessionNotFound", f"invalid session id {session_id!r}")
        return self.dir / f"{session_id}.jsonl"

    def _write(self, path: Path, ops: list[dict], mode: str = "a") -> None:
        with open(path, mode, encoding="utf-8") as f:
            for op in ops:
                f.write(json.dumps(op, ensure_ascii=False, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def _replay(self, session_id: str) -> tuple[SessionRecord, dict[str, TimelineEntry]]:
        record, entries, _ = self._replay_full(session_id)
        return record, entries

    def _replay_full(self, session_id: str) -> tuple[SessionRecord, dict[str, TimelineEntry], int]:
        path = self._path(session_id)
        if not path.is_file():
            raise ConversationError("SessionNotFound", session_id)
        record: Optional[SessionRecord] = None
        entries: dict[str, TimelineEntry] = {}
        seq_floor = 0
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
        for n, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                op = json.loads(line)
            except json.JSONDecodeError:
                print(f"[conversation] WARN {path.name}:{n}: skipping a half-written line", flush=True)
                continue
            kind = op.get("op")
            if kind == "session":
                record = SessionRecord.from_dict(op["record"])
            elif record is None:
                continue
            elif kind == "config":
                record.config = SessionConfig.from_dict(op["config"])
            elif kind == "seq_floor":
                seq_floor = max(seq_floor, int(op.get("seq") or 0))
            elif kind == "close":
                record.closed_at = float(op.get("closed_at") or time.time())
            elif kind == "append":
                e = TimelineEntry.from_dict(op["entry"])
                entries[e.entry_id] = e
            elif kind == "status":
                e = entries.get(op.get("entry_id"))
                if e is not None:
                    e.status, e.text = EntryStatus(op["status"]), op.get("text", e.text)
                    e.committed_at = float(op.get("committed_at") or time.time())
                    if op.get("meta"):
                        e.meta.update(op["meta"])
        if record is None:
            raise ConversationError("SessionNotFound", f"{session_id} (log has no session header)")
        return record, entries, seq_floor

    # --- IConversationStore ----------------------------------------------------
    def create_session(self, record: SessionRecord) -> None:
        with self._lock:
            path = self._path(record.session_id)
            if path.exists():
                raise ConversationError("InvalidArgument", f"session {record.session_id} already exists")
            self._write(path, [{"op": "session", "record": record.to_dict()}], mode="x")

    def load_session(self, session_id: str) -> SessionRecord:
        with self._lock:
            return self._replay(session_id)[0]

    def find_open_session(self, persona_id: str, client_id: str) -> Optional[str]:
        best: Optional[SessionRecord] = None
        for rec in self.list_sessions():
            if rec.persona_id == persona_id and rec.client_id == client_id and not rec.closed_at:
                if best is None or rec.created_at > best.created_at:
                    best = rec
        return best.session_id if best else None

    def update_config(self, session_id: str, config: SessionConfig) -> None:
        with self._lock:
            self._write(self._path(session_id), [{"op": "config", "config": config.to_dict()}])

    def close_session(self, session_id: str, closed_at: float) -> None:
        with self._lock:
            self._write(self._path(session_id), [{"op": "close", "closed_at": closed_at}])

    def append(self, entry: TimelineEntry) -> None:
        with self._lock:
            self._write(self._path(entry.session_id), [{"op": "append", "entry": entry.to_dict()}])

    def update_status(self, session_id, entry_id, status, text, committed_at, meta=None) -> None:
        op = {"op": "status", "entry_id": entry_id, "status": EntryStatus(status).value, "text": text,
              "committed_at": committed_at}
        if meta:
            op["meta"] = meta
        with self._lock:
            self._write(self._path(session_id), [op])

    def load_entries(self, session_id: str) -> list[TimelineEntry]:
        with self._lock:
            _, entries = self._replay(session_id)
            pending = {e.entry_id for e in entries.values() if e.status is EntryStatus.PENDING}
            out = _fail_pending(sorted(entries.values(), key=lambda e: e.seq), time.time())
            for e in out:
                if e.entry_id in pending:     # persist once: the broker died while this reply was generated
                    self.update_status(session_id, e.entry_id, e.status, e.text, e.committed_at, {"failed_on_load": True})
            return out

    def max_seq(self, session_id: str) -> int:
        with self._lock:
            _, entries, floor = self._replay_full(session_id)
        return max([floor] + [e.seq for e in entries.values()])

    def _move_to_archive(self, session_id: str, should_archive) -> int:
        with self._lock:
            record, entries, floor = self._replay_full(session_id)
            old = [e for e in entries.values() if should_archive(e)]
            if not old:
                return 0
            floor = max([floor] + [e.seq for e in entries.values()])
            keep = sorted((e for e in entries.values() if not should_archive(e)), key=lambda e: e.seq)
            archive = self.dir / f"{session_id}.archive.jsonl"
            self._write(archive, [{"op": "append", "entry": e.to_dict()} for e in sorted(old, key=lambda e: e.seq)])
            path = self._path(session_id)
            tmp = path.with_suffix(".jsonl.tmp")
            self._write(tmp, [{"op": "session", "record": record.to_dict()}, {"op": "seq_floor", "seq": floor}]
                        + [{"op": "append", "entry": e.to_dict()} for e in keep], mode="w")
            os.replace(tmp, path)
            return len(old)

    def archive_before(self, session_id: str, before: float) -> int:
        return self._move_to_archive(session_id, lambda e: e.is_final and e.committed_at < before)

    def clear(self, session_id: str) -> int:
        return self._move_to_archive(session_id, lambda e: True)

    def list_sessions(self) -> list[SessionRecord]:
        out = []
        with self._lock:
            for path in sorted(self.dir.glob("*.jsonl")):
                if path.name.endswith(".archive.jsonl"):
                    continue
                try:
                    out.append(self._replay(path.stem)[0])
                except ConversationError:
                    continue
        return out
