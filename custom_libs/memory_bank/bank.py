"""
MemoryBank: Void's long-term memory over PostgreSQL. Chats (through PostgresConversationStore), documents,
pictures, what each model said about them, and second opinions on it.

Embedders are injected and optional. Without one the bank still stores everything and recalls by words;
backfill() adds the vectors later. Text and vision vectors are separate spaces.

BankIndexer plugs the bank into the conversation framework in place of embeddings.MemoryIndexer.
"""

from __future__ import annotations

import hashlib
import io
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional, Protocol

import numpy

from conversation.embeddings import INDEXED_KINDS
from conversation.media import image_format
from conversation.model import TimelineEntry

from .db import Database, clean, migrate
from .provenance import ModelRegistry
from .store import PostgresConversationStore
from .writer import AsyncWriter

DIMS = 768
CHUNK_CHARS, CHUNK_OVERLAP = 1600, 200
MAX_IMAGE_BYTES = 16 * 1024 * 1024


class ITextEmbedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...          # passages
    def embed_query(self, text: str) -> list[float]: ...


class IVisionEmbedder(Protocol):
    model: str

    def embed_images(self, images: list[bytes]) -> list[list[float]]: ...
    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...    # into the same space as the images


@dataclass
class Memory:
    source: str            # 'entry', 'document', or 'unspoken' (what an interrupted reply never got to say)
    id: str
    session_id: Optional[str]
    actor: str             # who said it; the file name for a document
    at: float
    text: str
    score: float
    similarity: Optional[float]
    model: Optional[str]   # the model that made it; None for a person, an event or a document
    trust: Optional[int]
    verdict: Optional[str]
    reviewer: Optional[str]

    def prompt_line(self) -> str:
        """For the model while it talks: no model names or review states (a small model talks about them instead)."""
        when, text = time.strftime("%Y-%m-%d", time.localtime(self.at)), _prompt_text(self.text)
        if self.source == "unspoken":
            return f'{when}: {self.actor} was interrupted here, and nobody has heard the rest, which was: "{text}"'
        return f"From the document {self.actor}: {text}" if self.source == "document" else f"{when}, {self.actor}: {text}"

    def line(self) -> str:
        """One prompt line: when, who, what, and how far to believe it."""
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.at))
        who = f"document {self.actor}" if self.source == "document" else self.actor
        origin = ""
        if self.model:
            origin = f" (by {self.model}, {'unreviewed' if not self.verdict else f'{self.verdict} by {self.reviewer}'})"
        if self.source == "unspoken":
            return f"{when} {who}{origin} was interrupted here, and nobody has heard the rest, which was: \"{self.text}\""
        return f"{when} {who}{origin}: {self.text}"


def _prompt_text(text: str) -> str:
    from conversation.clean import without_event_lines
    return without_event_lines(text)


def vector_literal(v: Any) -> Optional[str]:
    """A pgvector literal, or None for a vector that can't be compared (wrong size, zero, NaN)."""
    a = numpy.asarray(v, dtype=numpy.float64).ravel()
    if a.size != DIMS or not numpy.isfinite(a).all() or not a.any():
        return None
    return "[" + ",".join(f"{x:.7g}" for x in a) + "]"


def split_text(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[tuple[int, str]]:
    """(start, chunk) pieces that cover the text, cut at a paragraph, line, sentence or word where possible."""
    out, start, n = [], 0, len(text)
    while start < n:
        end = min(n, start + size)
        if end < n:
            window = text[start + size // 2:end]
            for mark in ("\n\n", "\n", ". ", " "):
                cut = window.rfind(mark)
                if cut >= 0:
                    end = start + size // 2 + cut + len(mark)
                    break
        if text[start:end].strip():
            out.append((start, text[start:end]))
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return out


class MemoryBank:
    def __init__(self, dsn: str, text: Optional[ITextEmbedder] = None, vision: Optional[IVisionEmbedder] = None,
                 apply_migrations: bool = True, journal: Optional[str] = None):
        """journal: a local file; conversation writes are then handed off (writer.py) instead of waited for."""
        if apply_migrations:
            migrate(dsn)
        self.db, self.models = Database(dsn), ModelRegistry()
        self.store = PostgresConversationStore(self.db, self.models)
        self.text, self.vision = text, vision
        if journal:
            self.store.writer = AsyncWriter(self.db, self.store.apply, journal)

    def _embedder_id(self, c, name: str, space: str) -> int:
        c.execute("INSERT INTO memory.embedders (name, space, dims) VALUES (%s, %s, %s) ON CONFLICT (name) DO NOTHING",
                  (name, space, DIMS))
        row = c.execute("SELECT embedder_id, space FROM memory.embedders WHERE name = %s", (name,)).fetchone()
        if row["space"] != space:
            raise ValueError(f"embedder {name!r} is already a {row['space']} embedder")
        return row["embedder_id"]

    def _put_vectors(self, table: str, key: str, embedder: str, space: str, ids: list, vectors: list) -> int:
        rows = [(i, lit) for i, v in zip(ids, vectors, strict=True) if (lit := vector_literal(v))]
        if len(rows) < len(ids):
            print(f"[memory] WARN {len(ids) - len(rows)} unusable vector(s) from {embedder} (need {DIMS} finite values)", flush=True)
        with self.db.tx() as c:
            emb = self._embedder_id(c, embedder, space)
            for i, lit in rows:     # the row may have been forgotten since it was embedded: then there is nothing to index
                c.execute(f"INSERT INTO memory.{table}_vectors ({key}, embedder_id, v) SELECT {key}, %s, %s::vector FROM memory.{ {'entry': 'entries', 'chunk': 'chunks', 'image': 'images', 'unspoken': 'entries'}[table] } "
                          f"WHERE {key} = %s ON CONFLICT DO NOTHING", (emb, lit, i))
        return len(rows)

    # ------------------------------------------------------------------ remember
    def index_entries(self, entries: list[TimelineEntry]) -> int:
        if not self.text or not entries:
            return 0
        with self.db.tx() as c:         # a resumed session submits all its entries again
            known = {r["entry_id"] for r in c.execute(
                "SELECT v.entry_id FROM memory.entry_vectors v JOIN memory.embedders b USING (embedder_id) "
                "WHERE b.name = %s AND v.entry_id = ANY (%s)", (self.text.model, [e.entry_id for e in entries])).fetchall()}
        entries = [e for e in entries if e.entry_id not in known]
        if not entries:
            return 0
        vectors = self.text.embed([f"{e.actor}: {e.text}" for e in entries])
        return self._put_vectors("entry", "entry_id", self.text.model, "text", [e.entry_id for e in entries], vectors)

    def index_unspoken(self, entries: list[TimelineEntry]) -> int:
        """What interrupted replies never got to say, searchable on its own (recall source 'unspoken')."""
        entries = [e for e in entries if str(e.meta.get("unspoken") or "").strip()]
        if not self.text or not entries:
            return 0
        with self.db.tx() as c:
            known = {r["entry_id"] for r in c.execute(
                "SELECT v.entry_id FROM memory.unspoken_vectors v JOIN memory.embedders b USING (embedder_id) "
                "WHERE b.name = %s AND v.entry_id = ANY (%s)", (self.text.model, [e.entry_id for e in entries])).fetchall()}
        entries = [e for e in entries if e.entry_id not in known]
        if not entries:
            return 0
        vectors = self.text.embed([f"{e.actor}: {e.meta['unspoken']}" for e in entries])
        return self._put_vectors("unspoken", "entry_id", self.text.model, "text", [e.entry_id for e in entries], vectors)

    def amend_entry(self, entry: TimelineEntry) -> None:
        """The entry's text was cut (barge-in): its vectors, of every embedder, are replaced."""
        with self.db.tx() as c:
            c.execute("DELETE FROM memory.entry_vectors WHERE entry_id = %s", (entry.entry_id,))
            c.execute("DELETE FROM memory.unspoken_vectors WHERE entry_id = %s", (entry.entry_id,))
        if entry.text.strip():
            self.index_entries([entry])
        self.index_unspoken([entry])

    def latest_unspoken(self, persona_id: Optional[str] = None, session_id: Optional[str] = None) -> Optional[Memory]:
        """The newest interrupted speech that has not been revisited."""
        with self.db.tx() as c:
            r = c.execute("SELECT 'unspoken' AS source, entry_id AS id, session_id, actor, at, unspoken AS text, 1.0 AS score, "
                          "NULL AS similarity, model, trust, NULL AS verdict, NULL AS reviewer FROM memory.interrupted "
                          "WHERE NOT was_revisited AND (%(p)s::text IS NULL OR persona_id = %(p)s) "
                          "AND (%(s)s::text IS NULL OR session_id = %(s)s) ORDER BY at DESC LIMIT 1",
                          {"p": persona_id, "s": session_id}).fetchone()
        return Memory(**r) if r else None

    def remember_document(self, filename: str, text: str, shared_by: str = "", session_id: Optional[str] = None,
                          mime: str = "text/plain", meta: Optional[dict] = None) -> int:
        """Stores a document once (by content), cut into searchable chunks. Returns document_id."""
        from psycopg.types.json import Jsonb
        text = clean(text)
        digest = hashlib.sha256(text.encode()).hexdigest()
        with self.db.tx() as c:
            row = c.execute("INSERT INTO memory.documents (sha256, filename, mime, text, shared_by, session_id, meta, created_at) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (sha256) DO NOTHING RETURNING document_id",
                            (digest, clean(filename), mime, text, clean(shared_by), session_id, Jsonb(clean(meta or {})),
                             time.time())).fetchone()
            if row is None:
                return c.execute("SELECT document_id FROM memory.documents WHERE sha256 = %s", (digest,)).fetchone()["document_id"]
            doc = row["document_id"]
            pieces = split_text(text)
            ids = [c.execute("INSERT INTO memory.chunks (document_id, ordinal, char_start, text) VALUES (%s, %s, %s, %s) "
                             "RETURNING chunk_id", (doc, n, start, piece)).fetchone()["chunk_id"]
                   for n, (start, piece) in enumerate(pieces)]
        if self.text and ids:
            try:        # stored already: without vectors it is found by words, and backfill() adds them later
                for i in range(0, len(ids), 16):
                    vectors = self.text.embed([f"{filename}: {p}" for _, p in pieces[i:i + 16]])
                    self._put_vectors("chunk", "chunk_id", self.text.model, "text", ids[i:i + 16], vectors)
            except Exception as e:
                print(f"[memory] WARN {filename} stored without vectors: {type(e).__name__}: {e}", flush=True)
        return doc

    def remember_image(self, data: bytes, entry_id: str) -> int:
        """Stores a picture once (by content) and ties it to the entry that describes it. Returns image_id."""
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError(f"picture is {len(data):,} bytes; the limit is {MAX_IMAGE_BYTES:,}")
        mime, width, height = f"image/{image_format(data)}", 0, 0
        try:
            from PIL import Image
            with Image.open(io.BytesIO(data)) as im:
                width, height = im.size
        except Exception:
            pass
        digest = hashlib.sha256(data).hexdigest()
        with self.db.tx() as c:
            c.execute("INSERT INTO memory.images (sha256, mime, width, height, bytes, created_at) VALUES (%s, %s, %s, %s, %s, %s) "
                      "ON CONFLICT (sha256) DO NOTHING", (digest, mime, width, height, data, time.time()))
            image_id = c.execute("SELECT image_id FROM memory.images WHERE sha256 = %s", (digest,)).fetchone()["image_id"]
            c.execute("INSERT INTO memory.image_notes (entry_id, image_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                      (entry_id, image_id))
            known = c.execute("SELECT 1 FROM memory.image_vectors v JOIN memory.embedders e USING (embedder_id) "
                              "WHERE v.image_id = %s AND e.name = %s",
                              (image_id, self.vision.model if self.vision else "")).fetchone()
        if self.vision and not known:
            try:
                self._put_vectors("image", "image_id", self.vision.model, "vision", [image_id], self.vision.embed_images([data]))
            except Exception as e:
                print(f"[memory] WARN picture {image_id} stored without a vector: {type(e).__name__}: {e}", flush=True)
        return image_id

    def image(self, image_id: int) -> Optional[dict]:
        with self.db.tx() as c:
            return c.execute("SELECT * FROM memory.images WHERE image_id = %s", (image_id,)).fetchone()

    # ------------------------------------------------------------------ recall
    def recall(self, query: str, k: int = 5, min_score: float = 0.35, exclude: Optional[set] = None,
               persona_id: Optional[str] = None, session_id: Optional[str] = None, own_replies: bool = True) -> list[Memory]:
        """own_replies=False leaves out what a model said or saw on camera, unless someone confirmed or corrected it."""
        query = clean(query or "").strip()
        if not query or k <= 0:
            return []
        vec = None
        if self.text:
            try:
                vec = vector_literal(self.text.embed_query(query))
            except Exception as e:
                print(f"[memory] WARN recalling by words only: {type(e).__name__}: {e}", flush=True)
        with self.db.tx() as c:
            rows = c.execute("SELECT r.* FROM memory.recall(%s, %s::vector, %s, %s, %s::real, %s::text[], %s, %s) r "
                             "LEFT JOIN memory.entries e ON r.source = 'entry' AND e.entry_id = r.id "
                             "WHERE %s OR coalesce(r.verdict IN ('confirmed','corrected'), false) OR r.source <> 'entry' "
                             "OR NOT (e.kind = 'REPLY' OR (e.kind = 'PERCEPTION' AND e.modality = 'VIDEO')) "
                             "ORDER BY r.score DESC, r.at DESC LIMIT %s",
                             (query, vec, self.text.model if self.text else None, k if own_replies else k + 60, min_score,
                              list(exclude or ()), persona_id, session_id, own_replies, k)).fetchall()
        return [Memory(**r) for r in rows]

    def find_images(self, query: Any, k: int = 5) -> list[dict]:
        """Pictures like this one (bytes) or of this (text). Needs the vision embedder."""
        if not self.vision:
            return []
        vectors = self.vision.embed_images([query]) if isinstance(query, bytes) else self.vision.embed_texts([query])
        lit = vector_literal(vectors[0])
        if lit is None:
            return []
        with self.db.tx() as c:
            return c.execute("SELECT * FROM memory.find_images(%s::vector, %s, %s)", (lit, self.vision.model, k)).fetchall()

    # ------------------------------------------------------------------ second opinions
    def needs_review(self, reviewer: str, limit: int = 50) -> list[dict]:
        with self.db.tx() as c:
            return c.execute("SELECT * FROM memory.needs_review(%s, %s)", (reviewer, limit)).fetchall()

    def review(self, entry_id: str, verdict: str, reviewer_model: Optional[str] = None, reviewed_by: str = "",
               correction: str = "", note: str = "") -> int:
        with self.db.tx() as c:
            return c.execute("INSERT INTO memory.reviews (entry_id, reviewer_id, reviewed_by, verdict, correction, note) "
                             "VALUES (%s, %s, %s, %s, %s, %s) RETURNING review_id",
                             (entry_id, self.models.id_for(c, reviewer_model), clean(reviewed_by), verdict,
                              clean(correction), clean(note))).fetchone()["review_id"]

    # ------------------------------------------------------------------ upkeep
    def backfill(self, batch: int = 32) -> dict:
        """Adds the vectors that are missing (embedder was off, new, or down). Safe to rerun."""
        done = {"entries": 0, "chunks": 0, "images": 0, "unspoken": 0}
        jobs = []
        if self.text:
            kinds = "('" + "','".join(sorted(k.value for k in INDEXED_KINDS)) + "')"
            jobs += [("entries", "entry", "entry_id", "text", self.text.model,
                      "SELECT entry_id AS id, actor || ': ' || text AS item FROM memory.entries t WHERE status IN ('COMMITTED','INTERRUPTED') "
                      f"AND text <> '' AND kind IN {kinds} AND archive_reason IS DISTINCT FROM 'cleared'", self.text.embed),
                     ("unspoken", "unspoken", "entry_id", "text", self.text.model,
                      "SELECT entry_id AS id, actor || ': ' || unspoken AS item FROM memory.entries t WHERE status = 'INTERRUPTED' "
                      "AND unspoken <> '' AND archive_reason IS DISTINCT FROM 'cleared'", self.text.embed),
                     ("chunks", "chunk", "chunk_id", "text", self.text.model,
                      "SELECT t.chunk_id AS id, d.filename || ': ' || t.text AS item FROM memory.chunks t JOIN memory.documents d USING (document_id) WHERE true",
                      self.text.embed)]
        if self.vision:
            jobs.append(("images", "image", "image_id", "vision", self.vision.model,
                         "SELECT image_id AS id, bytes AS item FROM memory.images t WHERE true", self.vision.embed_images))
        for label, table, key, space, name, select, embed in jobs:
            failed: list = []
            while True:
                with self.db.tx() as c:
                    emb = self._embedder_id(c, name, space)
                    rows = c.execute(f"{select} AND NOT EXISTS (SELECT 1 FROM memory.{table}_vectors v WHERE v.{key} = t.{key} "
                                     f"AND v.embedder_id = %s) AND NOT (t.{key} = ANY (%s)) ORDER BY t.{key} LIMIT %s",
                                     (emb, failed, batch)).fetchall()
                if not rows:
                    break
                ids = [r["id"] for r in rows]
                done[label] += self._put_vectors(table, key, name, space, ids, embed([r["item"] for r in rows]))
                failed += ids       # stored now, or unusable: either way not again in this run
        return done

    def forget_session(self, session_id: str) -> int:
        """Deletes a session for good: entries, vectors, reviews, and pictures nothing else refers to."""
        with self.db.tx() as c:
            n = c.execute("DELETE FROM memory.sessions WHERE session_id = %s", (session_id,)).rowcount
            c.execute("DELETE FROM memory.images i WHERE NOT EXISTS (SELECT 1 FROM memory.image_notes n WHERE n.image_id = i.image_id)")
        return n

    def forget_document(self, document_id: int) -> int:
        with self.db.tx() as c:
            return c.execute("DELETE FROM memory.documents WHERE document_id = %s", (document_id,)).rowcount

    def close(self) -> None:
        if self.store.writer is not None:
            self.store.writer.close()
        self.db.close()


# =============================================================================
# The conversation framework's side
# =============================================================================

class _KeepsEverything:
    """IVectorIndex.drop_session: a closed session is still remembered, and clear() marks its entries."""

    def drop_session(self, session_id: str) -> None:
        pass


class BankIndexer:
    """Stands in for embeddings.MemoryIndexer: remembers in the background (never delays a reply) and recalls
    across sessions. recall_scope: 'all' conversations, those of the same 'persona', or only this 'session'."""

    def __init__(self, bank: MemoryBank, recall_scope: str = "all", batch: int = 16, max_queue: int = 2000):
        if recall_scope not in ("all", "persona", "session"):
            raise ValueError(f"recall_scope {recall_scope!r}: use all, persona or session")
        self.bank, self.recall_scope, self.batch, self.index = bank, recall_scope, batch, _KeepsEverything()
        self._q: "queue.Queue[tuple]" = queue.Queue(max_queue)
        self._pending, self._cv, self.errors = 0, threading.Condition(), 0
        self._put(("backfill",))        # what a crash or an outage left without vectors
        threading.Thread(target=self._run, name="memory-bank", daemon=True).start()

    def _put(self, job: tuple, after: str = "") -> None:
        """after: an entry id or "session:<id>". The job starts when that is in the database (the write's callback),
        so a vector, picture or document never arrives before the record it belongs to."""
        with self._cv:
            self._pending += 1

        def start(error: Optional[Exception]) -> None:
            try:
                if error is None:
                    self._q.put_nowait(job)
                    return
            except queue.Full:      # the entry itself is stored; backfill() finds it
                pass
            self.errors += 1
            with self._cv:
                self._pending -= 1
                self._cv.notify_all()

        if after:
            self.bank.store.after_saved(after, start)
        else:
            start(None)

    def submit(self, entry: TimelineEntry) -> None:
        if entry.rendered and entry.kind in INDEXED_KINDS and (entry.text.strip() or entry.meta.get("unspoken")) and self.bank.text:
            self._put(("entry", entry), entry.entry_id)

    def amend(self, entry: TimelineEntry) -> None:
        self._put(("amend", entry), entry.entry_id)

    def remember_document(self, filename: str, text: str, shared_by: str, session_id: str) -> None:
        self._put(("document", filename, text, shared_by, session_id), f"session:{session_id}")

    def remember_image(self, data: bytes, entry: TimelineEntry) -> None:
        self._put(("image", data, entry.entry_id), entry.entry_id)

    def _run(self) -> None:
        while True:
            jobs = [self._q.get()]
            while len(jobs) < self.batch:
                try:
                    jobs.append(self._q.get_nowait())
                except queue.Empty:
                    break
            entries = [j[1] for j in jobs if j[0] == "entry"]
            spoken = [e for e in entries if e.text.strip()]
            work = ([lambda: self.bank.index_entries(spoken)] if spoken else [])
            work += ([lambda: self.bank.index_unspoken(entries)] if entries else [])
            work += [lambda j=j: self.bank.amend_entry(j[1]) for j in jobs if j[0] == "amend"]
            work += [self.bank.backfill for j in jobs if j[0] == "backfill"]
            work += [lambda j=j: self.bank.remember_document(*j[1:]) for j in jobs if j[0] == "document"]
            work += [lambda j=j: self.bank.remember_image(*j[1:]) for j in jobs if j[0] == "image"]
            for step in work:
                try:
                    step()
                except Exception as e:      # memory must never take the conversation down
                    self.errors += 1
                    print(f"[memory] WARN {type(e).__name__}: {e}", flush=True)
            with self._cv:
                self._pending -= len(jobs)
                self._cv.notify_all()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        with self._cv:
            return self._cv.wait_for(lambda: self._pending <= 0, timeout)

    def recall(self, *a, **k) -> list:
        return []           # recall_memories covers this session too

    def mark_revisited(self, session_id: str, entry_id: str, meta: dict) -> None:
        self.bank.store.mark_revisited(session_id, entry_id, meta)

    def latest_unspoken(self, session_id: str, persona_id: str) -> Optional[Memory]:
        try:
            return self.bank.latest_unspoken(persona_id if self.recall_scope == "persona" else None,
                                             session_id if self.recall_scope == "session" else None)
        except Exception as e:
            self.errors += 1
            print(f"[memory] WARN interrupted speech not found: {type(e).__name__}: {e}", flush=True)
            return None

    def recall_memories(self, session_id: str, persona_id: str, query: str, k: int, exclude: set,
                        min_score: float) -> list[Memory]:
        try:
            return self.bank.recall(query, k, min_score, exclude,
                                    persona_id if self.recall_scope == "persona" else None,
                                    session_id if self.recall_scope == "session" else None, own_replies=False)
        except Exception as e:
            self.errors += 1
            print(f"[memory] WARN recall failed: {type(e).__name__}: {e}", flush=True)
            return []
