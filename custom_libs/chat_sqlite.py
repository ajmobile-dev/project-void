"""
chat_sqlite — the desk apps' chat store: one SQLite file per back end, on disk, used as cache and memory.

    /python/databases/sqlite/gemini.db      bin/gideon_desk (Gemini through agy)
    /python/databases/sqlite/ai_studio.db   bin/gemma_desk  (Gemma / Gemini through AI Studio)

Tables
    chats    one row per chat: title, renamed/archived flags, user, assistant name, model, times, and `state`
             (the AI Studio engine's model history as JSON; agy keeps its own, so NULL there).
    entries  one row per message: chat, seq, ts (UTC ISO), role (user|assistant), author (the username, or
             "user"; the assistant's name, or the model's name), model id, text, response (JSON: the ACP
             updates of the turn, stop reason, usage), embedding (float32 BLOB) and embed_model.
    entries_fts  FTS5 index over entries.text (kept by triggers) for word search.

Vector search uses sqlite-vec's vec_distance_cosine() over entries.embedding when the extension loads,
otherwise numpy over the same blobs. Embeddings come from a local sentence-transformers model
(all-MiniLM-L6-v2, 384 dims, offline) on a background thread, so a write never waits for one.

WAL mode and a busy timeout let two processes (the desk and bin/gemma_acp) share a file.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

DB_DIR = Path("/python/databases/sqlite")
DB_FILES = {"agy": DB_DIR / "gemini.db", "gemma": DB_DIR / "ai_studio.db", "void": DB_DIR / "void.db"}
EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBED_DIMS = 384
HF_CACHE = "/python/hf_repo/hub"
MIN_SCORE = 0.25   # cosine below this is noise for MiniLM

log = logging.getLogger("chat_sqlite")

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id        TEXT PRIMARY KEY,
    backend   TEXT NOT NULL,
    title     TEXT NOT NULL DEFAULT '',
    renamed   INTEGER NOT NULL DEFAULT 0,
    archived  INTEGER NOT NULL DEFAULT 0,
    cwd       TEXT NOT NULL DEFAULT '',
    user      TEXT NOT NULL DEFAULT 'user',
    agent     TEXT NOT NULL DEFAULT '',
    model     TEXT NOT NULL DEFAULT '',
    created   TEXT NOT NULL,
    updated   TEXT NOT NULL,
    state     TEXT
);
CREATE INDEX IF NOT EXISTS chats_updated ON chats(updated DESC);

CREATE TABLE IF NOT EXISTS entries (
    id          INTEGER PRIMARY KEY,
    chat_id     TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,
    ts          TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    author      TEXT NOT NULL,
    model       TEXT NOT NULL DEFAULT '',
    text        TEXT NOT NULL DEFAULT '',
    response    TEXT,
    embedding   BLOB,
    embed_model TEXT,
    UNIQUE (chat_id, seq)
);
CREATE INDEX IF NOT EXISTS entries_chat ON entries(chat_id, seq);
CREATE INDEX IF NOT EXISTS entries_unembedded ON entries(id) WHERE embedding IS NULL;

CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(text, content='entries', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
    INSERT INTO entries_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE OF text ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO entries_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

INSTR_BLOCK = re.compile(r"^⟦instruction-sets⟧.*?⟦/instruction-sets⟧\s*", re.S)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def plain(text: str) -> str:
    """The message without the instruction-sets block the desk puts in front of some prompts."""
    return INSTR_BLOCK.sub("", text or "")


def title_from(text: str) -> str:
    t = " ".join(plain(text).split())
    return (t[:60].rsplit(" ", 1)[0] + "…") if len(t) > 60 else t


class ChatDB:
    """Thread-safe store over one SQLite file. Each thread gets its own connection."""

    def __init__(self, path: str | Path, backend: str = "") -> None:
        self.path = Path(path)
        self.backend = backend
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self.vec = False
        with self._conn() as c:
            c.executescript(SCHEMA)
            c.execute("INSERT OR IGNORE INTO meta VALUES ('embed_model', ?), ('embed_dims', ?)",
                      (EMBED_MODEL, str(EMBED_DIMS)))
        self._embedder: Any = None
        self._embed_lock = threading.Lock()
        self._jobs: queue.Queue[int | None] | None = None

    # ---- connections ----------------------------------------------------------------------------------
    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=True)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=10000")
            try:
                import sqlite_vec
                c.enable_load_extension(True)
                sqlite_vec.load(c)
                c.enable_load_extension(False)
                self.vec = True
            except Exception as exc:                       # numpy fallback in search()
                log.debug("sqlite-vec not loaded: %s", exc)
            self._local.conn = c
        return _Tx(c)  # type: ignore[return-value]

    def q(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._conn() as c:
            return c.execute(sql, tuple(args)).fetchall()

    # ---- chats ------------------------------------------------------------------------------------
    def ensure_chat(self, chat_id: str, *, cwd: str = "", user: str = "", agent: str = "", model: str = "") -> None:
        t = now_iso()
        with self._conn() as c:
            c.execute("INSERT OR IGNORE INTO chats(id, backend, cwd, user, agent, model, created, updated) "
                      "VALUES (?,?,?,?,?,?,?,?)", (chat_id, self.backend, cwd, user or "user", agent, model, t, t))

    def set_cwd(self, chat_id: str, cwd: str) -> None:
        """The chat moved to another working folder (v8's folder chip); it lists under that folder from now on."""
        with self._conn() as c:
            c.execute("UPDATE chats SET cwd=? WHERE id=?", (cwd, chat_id))

    def chat(self, chat_id: str) -> dict[str, Any] | None:
        rows = self.q("SELECT * FROM chats WHERE id=?", (chat_id,))
        return dict(rows[0]) if rows else None

    def list_chats(self, cwd: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """Chats that have at least one message, newest first."""
        sql = ("SELECT c.id, c.title, c.renamed, c.archived, c.updated, c.model, "
               "(SELECT count(*) FROM entries e WHERE e.chat_id=c.id) AS n FROM chats c "
               "WHERE EXISTS (SELECT 1 FROM entries e WHERE e.chat_id=c.id)")
        args: list[Any] = []
        if cwd is not None:
            sql += " AND c.cwd=?"
            args.append(cwd)
        sql += " ORDER BY c.updated DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.q(sql, args)]

    def set_title(self, chat_id: str, title: str, *, by_user: bool = False) -> None:
        title = " ".join((title or "").split())[:120]
        if not title:
            return
        with self._conn() as c:
            if by_user:
                c.execute("UPDATE chats SET title=?, renamed=1 WHERE id=?", (title, chat_id))
            else:   # the agent's or the first message's title never replaces a rename
                c.execute("UPDATE chats SET title=? WHERE id=? AND renamed=0", (title, chat_id))

    def set_archived(self, chat_id: str, archived: bool) -> None:
        with self._conn() as c:
            c.execute("UPDATE chats SET archived=? WHERE id=?", (1 if archived else 0, chat_id))

    def set_model(self, chat_id: str, model: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE chats SET model=? WHERE id=?", (model, chat_id))

    def delete_chat(self, chat_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM chats WHERE id=?", (chat_id,))   # entries go with it (ON DELETE CASCADE)

    # ---- engine memory (AI Studio back end) -------------------------------------------------------------
    def save_state(self, chat_id: str, state: dict[str, Any], *, cwd: str = "", model: str = "",
                   title: str = "") -> None:
        t = now_iso()
        with self._conn() as c:
            c.execute("INSERT INTO chats(id, backend, cwd, model, created, updated, state, title) "
                      "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, "
                      "model=excluded.model, updated=excluded.updated, "
                      "title=CASE WHEN chats.title='' THEN excluded.title ELSE chats.title END",
                      (chat_id, self.backend, cwd, model, t, t, json.dumps(state, ensure_ascii=False), title))

    def load_state(self, chat_id: str) -> dict[str, Any] | None:
        rows = self.q("SELECT state FROM chats WHERE id=?", (chat_id,))
        return json.loads(rows[0]["state"]) if rows and rows[0]["state"] else None

    # ---- entries ----------------------------------------------------------------------------------
    def add_entry(self, chat_id: str, role: str, author: str, text: str, *, model: str = "",
                  response: dict[str, Any] | None = None) -> int:
        t = now_iso()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            seq = c.execute("SELECT coalesce(max(seq), 0) + 1 FROM entries WHERE chat_id=?", (chat_id,)).fetchone()[0]
            cur = c.execute("INSERT INTO entries(chat_id, seq, ts, role, author, model, text, response) "
                            "VALUES (?,?,?,?,?,?,?,?)",
                            (chat_id, seq, t, role, author, model, text,
                             json.dumps(response, ensure_ascii=False) if response is not None else None))
            c.execute("UPDATE chats SET updated=?, model=CASE WHEN ?<>'' THEN ? ELSE model END WHERE id=?",
                      (t, model, model, chat_id))
            if role == "user":
                c.execute("UPDATE chats SET title=? WHERE id=? AND title='' AND renamed=0",
                          (title_from(text), chat_id))
            c.execute("COMMIT")
            entry_id = cur.lastrowid
        if self._jobs is not None:
            self._jobs.put(entry_id)
        return entry_id

    def annotate_last_reply(self, chat_id: str, **fields: Any) -> bool:
        """Merge fields into the response JSON of the chat's latest assistant entry (e.g. spoken=..., interrupted=True
        after a barge-in). Returns False when the chat has no reply yet."""
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT id, response FROM entries WHERE chat_id=? AND role='assistant' "
                            "ORDER BY seq DESC LIMIT 1", (chat_id,)).fetchone()
            if row is None:
                c.execute("COMMIT")
                return False
            response = json.loads(row[1]) if row[1] else {}
            response.update(fields)
            c.execute("UPDATE entries SET response=? WHERE id=?", (json.dumps(response, ensure_ascii=False), row[0]))
            c.execute("COMMIT")
        return True

    def entries(self, chat_id: str) -> list[dict[str, Any]]:
        out = []
        for r in self.q("SELECT id, seq, ts, role, author, model, text, response FROM entries "
                        "WHERE chat_id=? ORDER BY seq", (chat_id,)):
            d = dict(r)
            d["response"] = json.loads(d["response"]) if d["response"] else None
            out.append(d)
        return out

    # ---- embeddings -------------------------------------------------------------------------------
    def start_embedder(self) -> None:
        """Embed new entries (and any left without a vector) on a background thread."""
        if self._jobs is not None:
            return
        self._jobs = queue.Queue()
        for r in self.q("SELECT id FROM entries WHERE embedding IS NULL ORDER BY id"):
            self._jobs.put(r["id"])
        threading.Thread(target=self._embed_loop, name="chat-embed", daemon=True).start()

    def _model(self):
        with self._embed_lock:
            if self._embedder is None:
                from sentence_transformers import SentenceTransformer
                self._embedder = SentenceTransformer(EMBED_MODEL, device="cpu", cache_folder=HF_CACHE,
                                                     local_files_only=True)
            return self._embedder

    def embed(self, texts: list[str]):
        import numpy
        vecs = self._model().encode([plain(t)[:4000] or " " for t in texts], normalize_embeddings=True,
                                    batch_size=16, show_progress_bar=False)
        return numpy.asarray(vecs, dtype="float32")

    def _embed_loop(self) -> None:
        while True:
            first = self._jobs.get()
            if first is None:
                return
            ids = [first]
            time.sleep(0.2)
            while not self._jobs.empty() and len(ids) < 32:
                ids.append(self._jobs.get())
            try:
                marks = ",".join("?" * len(ids))
                rows = self.q(f"SELECT id, text FROM entries WHERE id IN ({marks}) AND embedding IS NULL", ids)
                if not rows:
                    continue
                vecs = self.embed([r["text"] for r in rows])
                with self._conn() as c:
                    c.executemany("UPDATE entries SET embedding=?, embed_model=? WHERE id=?",
                                  [(v.tobytes(), EMBED_MODEL, r["id"]) for r, v in zip(rows, vecs)])
            except Exception:
                log.exception("embedding failed for %s", ids)

    # ---- search -----------------------------------------------------------------------------------
    def search(self, text: str, limit: int = 20, cwd: str | None = None) -> list[dict[str, Any]]:
        """Messages closest in meaning to `text` (cosine), plus exact word hits, one best hit per chat."""
        text = text.strip()
        if not text:
            return []
        hits: dict[int, float] = {}
        try:
            qv = self.embed([text])[0]
            if self.vec:
                rows = self.q("SELECT e.id, vec_distance_cosine(e.embedding, ?) AS d FROM entries e "
                              "JOIN chats c ON c.id=e.chat_id WHERE e.embedding IS NOT NULL"
                              + (" AND c.cwd=?" if cwd is not None else "") + " ORDER BY d LIMIT ?",
                              [qv.tobytes()] + ([cwd] if cwd is not None else []) + [limit * 4])
                hits = {r["id"]: 1.0 - r["d"] for r in rows}
            else:
                import numpy
                rows = self.q("SELECT e.id, e.embedding FROM entries e JOIN chats c ON c.id=e.chat_id "
                              "WHERE e.embedding IS NOT NULL" + (" AND c.cwd=?" if cwd is not None else ""),
                              [cwd] if cwd is not None else [])
                if rows:
                    m = numpy.frombuffer(b"".join(r["embedding"] for r in rows), dtype="float32").reshape(len(rows), -1)
                    sims = m @ qv
                    for i in numpy.argsort(-sims)[:limit * 4]:
                        hits[rows[int(i)]["id"]] = float(sims[int(i)])
        except Exception as exc:
            log.warning("vector search unavailable: %s", exc)
        words = " OR ".join('"' + w.replace('"', "") + '"' for w in text.split()[:8] if len(w) > 2)
        try:
            for r in self.q("SELECT rowid FROM entries_fts WHERE entries_fts MATCH ? LIMIT ?", (words, limit * 4)):
                hits[r["rowid"]] = hits.get(r["rowid"], 0.0) + 0.3   # shared words lift the score
        except sqlite3.OperationalError:   # e.g. a query with no usable words
            pass
        hits = {k: v for k, v in hits.items() if v >= MIN_SCORE}
        if not hits:
            return []
        marks = ",".join("?" * len(hits))
        rows = self.q(f"SELECT e.id, e.chat_id, e.role, e.author, e.ts, e.text, c.title, c.archived FROM entries e "
                      f"JOIN chats c ON c.id=e.chat_id WHERE e.id IN ({marks})"
                      + (" AND c.cwd=?" if cwd is not None else ""),
                      list(hits) + ([cwd] if cwd is not None else []))
        best: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            d["score"] = round(hits[d["id"]], 4)
            d["snippet"] = " ".join(plain(d.pop("text")).split())[:160]
            if d["chat_id"] not in best or d["score"] > best[d["chat_id"]]["score"]:
                best[d["chat_id"]] = d
        return sorted(best.values(), key=lambda d: d["score"], reverse=True)[:limit]


class _Tx:
    """`with db._conn() as c:` hands out the thread's connection (autocommit; BEGIN/COMMIT where needed)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.c = conn

    def __enter__(self) -> sqlite3.Connection:
        return self.c

    def __exit__(self, kind, *_: Any) -> None:
        if kind is not None and self.c.in_transaction:
            self.c.execute("ROLLBACK")


def new_id() -> str:
    return str(uuid.uuid4())
