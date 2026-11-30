"""
Memory search for conversations: embeddings of committed entries, and recall of the ones that matter for
the current input but have scrolled out of the prompt window.

Off by default: the broker passes an embedder only when one is configured (VOID_EMBED_URL). Pieces:
  IEmbedder            texts -> vectors.  HttpEmbedder: any OpenAI-compatible /v1/embeddings endpoint,
                       e.g. llama-server started with --embeddings and EmbeddingGemma.
  IVectorIndex         store / search vectors per session.  InMemoryVectorIndex now; a PgVectorIndex over
                       schema.sql's chat_embeddings table later (same methods).
  MemoryIndexer        embeds committed entries on a background thread (never delays a reply), and answers
                       recall() queries for the PromptAssembler.

No Pyro5, requests or UI imports (HTTP uses urllib from the standard library).
"""

from __future__ import annotations

import json
import queue
import threading
import time
import urllib.request
from typing import Optional, Protocol

import numpy

from .model import EntryKind, TimelineEntry

# Kinds worth remembering. TOOL_CALL is noise ("Executed f(x)"); the TOOL_RESULT carries the content.
INDEXED_KINDS = {EntryKind.UTTERANCE, EntryKind.REPLY, EntryKind.PERCEPTION, EntryKind.DOCUMENT,
                 EntryKind.TOOL_RESULT, EntryKind.NOTICE}


class IEmbedder(Protocol):
    model: str
    dims: int

    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class IVectorIndex(Protocol):
    def add(self, session_id: str, entry_id: str, seq: int, model: str, vector: list[float]) -> None:
        ...

    def search(self, session_id: str, model: str, vector: list[float], k: int,
               max_seq: Optional[int] = None, exclude: Optional[set] = None) -> list[tuple[str, float]]:
        """[(entry_id, cosine score)], best first."""
        ...

    def drop_session(self, session_id: str) -> None:
        ...


class HttpEmbedder:
    """OpenAI-compatible POST {base_url}/v1/embeddings {"input": [...], "model": ...}."""

    def __init__(self, base_url: str, model: str = "embedding", api_key: Optional[str] = None,
                 dims: int = 0, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/").removesuffix("/v1")
        self.model, self.dims, self.api_key, self.timeout = model, dims, api_key, timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        body = json.dumps({"input": texts, "model": self.model}).encode()
        req = urllib.request.Request(f"{self.base_url}/v1/embeddings", body, {"Content-Type": "application/json"})
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            data = json.load(r)["data"]
        vectors = [d["embedding"] for d in sorted(data, key=lambda d: d.get("index", 0))]
        if vectors and not self.dims:
            self.dims = len(vectors[0])
        return vectors


class InMemoryVectorIndex:
    def __init__(self):
        self._lock = threading.Lock()
        # session -> model -> (entry_ids, seqs, unit vectors as rows)
        self._data: dict[str, dict[str, tuple[list[str], list[int], list[numpy.ndarray]]]] = {}

    def add(self, session_id, entry_id, seq, model, vector) -> None:
        v = numpy.asarray(vector, dtype=numpy.float32)
        n = float(numpy.linalg.norm(v))
        if n == 0.0:
            return
        with self._lock:
            ids, seqs, vecs = self._data.setdefault(session_id, {}).setdefault(model, ([], [], []))
            ids.append(entry_id)
            seqs.append(int(seq))
            vecs.append(v / n)

    def search(self, session_id, model, vector, k, max_seq=None, exclude=None):
        with self._lock:
            ids, seqs, vecs = self._data.get(session_id, {}).get(model, ([], [], []))
            ids, seqs, vecs = list(ids), list(seqs), list(vecs)
        if not ids or k <= 0:
            return []
        q = numpy.asarray(vector, dtype=numpy.float32)
        q = q / (float(numpy.linalg.norm(q)) or 1.0)
        scores = numpy.stack(vecs) @ q
        exclude = exclude or set()
        ranked = sorted(range(len(ids)), key=lambda i: (-float(scores[i]), -seqs[i]))
        out = []
        for i in ranked:
            if ids[i] in exclude or (max_seq is not None and seqs[i] > max_seq):
                continue
            out.append((ids[i], float(scores[i])))
            if len(out) >= k:
                break
        return out

    def remove(self, session_id, entry_id) -> None:
        with self._lock:
            for ids, seqs, vecs in self._data.get(session_id, {}).values():
                while entry_id in ids:
                    i = ids.index(entry_id)
                    del ids[i], seqs[i], vecs[i]

    def drop_session(self, session_id) -> None:
        with self._lock:
            self._data.pop(session_id, None)


class MemoryIndexer:
    """Embeds committed entries in the background; recall() embeds the query and searches."""

    def __init__(self, embedder: IEmbedder, index: IVectorIndex, batch: int = 16):
        self.embedder, self.index, self.batch = embedder, index, batch
        self._q: "queue.Queue[TimelineEntry]" = queue.Queue()
        self._pending = 0
        self._cv = threading.Condition()
        self.errors = 0
        self._thread = threading.Thread(target=self._run, name="conversation-embedder", daemon=True)
        self._thread.start()

    @staticmethod
    def wants(entry: TimelineEntry) -> bool:
        return entry.rendered and entry.kind in INDEXED_KINDS and bool(entry.text.strip())

    def submit(self, entry: TimelineEntry) -> None:
        if self.wants(entry):
            with self._cv:
                self._pending += 1
            self._q.put(entry)

    def amend(self, entry: TimelineEntry) -> None:
        """The entry's text was cut (barge-in): what was never said must not be found."""
        with self._cv:
            self._pending += 1
        self._q.put(entry)

    def _run(self):
        while True:
            items = [self._q.get()]
            while len(items) < self.batch:
                try:
                    items.append(self._q.get_nowait())
                except queue.Empty:
                    break
            try:
                for e in items:         # a new text replaces the old one
                    if hasattr(self.index, "remove"):
                        self.index.remove(e.session_id, e.entry_id)
                items_now = [e for e in {e.entry_id: e for e in items}.values() if self.wants(e)]
                vectors = self.embedder.embed([f"{e.actor}: {e.text}" for e in items_now]) if items_now else []
                for e, v in zip(items_now, vectors):
                    self.index.add(e.session_id, e.entry_id, e.seq, self.embedder.model, v)
            except Exception as ex:  # never let the indexer die; recall just finds less
                self.errors += 1
                print(f"[conversation] WARN embedding {len(items)} entries failed: {type(ex).__name__}: {ex}", flush=True)
            finally:
                with self._cv:
                    self._pending -= len(items)
                    self._cv.notify_all()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        """For tests and shutdown: wait until everything submitted has been indexed."""
        deadline = time.time() + timeout
        with self._cv:
            while self._pending > 0:
                left = deadline - time.time()
                if left <= 0:
                    return False
                self._cv.wait(left)
        return True

    def recall(self, session_id: str, query: str, k: int, max_seq: int, exclude: set,
               min_score: float = 0.0) -> list[tuple[str, float]]:
        if not query.strip() or k <= 0:
            return []
        try:
            [qv] = self.embedder.embed([query])
        except Exception as ex:
            print(f"[conversation] WARN recall embedding failed: {type(ex).__name__}: {ex}", flush=True)
            return []
        hits = self.index.search(session_id, self.embedder.model, qv, k, max_seq=max_seq, exclude=exclude)
        return [(i, s) for i, s in hits if s >= min_score]
