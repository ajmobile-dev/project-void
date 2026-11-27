"""RagService: index documents and answer questions from them, over Pyro5.

One service for the three retrieval-augmented generation examples:

* rag_llama-3.2/_test2: pgvector + all-MiniLM-L6-v2 + Llama 3.2 3B pipeline
  (the PostgreSQL RAG example);
* inference_clients/inference_client2.py: LangChain text splitter + FAISS +
  Hugging Face Inference API;
* rag_llama-3.2/pipeline_simple: the same prompt with an empty context.

``store='pgvector'`` uses PostgreSQL (``BECK_PG_DSN``); ``store='memory'``
keeps vectors in process (good for tests and small corpora). Answers come
from InferenceService (local transformers or the HF Inference API), so the
generation code lives in one place.

Merged with Gideon's RAGUtility (Luther, 2026-11-27): PDF/DOCX files and whole
directories (add_file, add_files), a retriever that returns a ready context
block for any chat model (query), JSON persistence for the memory store
(save_index / load_index; never pickle), and ingest_url, which chains the
allowlisted WebUtils fetch into the knowledge base. The store defaults to
PEGASUS_RAG_STORE (memory or pgvector).

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

from pegasus.common import BeckService, env, expose, paths, service_method
from pegasus.utilities import prompt_templates

from .embeddings import DEFAULT_EMBEDDING_MODEL, Embedder, chunk_text
from .vector_stores import MemoryVectorStore, PgVectorStore


@expose
class RagService(BeckService):
    object_id = "pegasus.rag"
    requirements = ("sentence_transformers",)

    def __init__(self, store: str | None = None, table: str = "llm_384_documents", schema: str = "public",
                 embedder=None, generator=None, web=None) -> None:
        super().__init__()
        self._embedder = embedder or Embedder(DEFAULT_EMBEDDING_MODEL)
        self._store_kind = store or env("RAG_STORE", "memory")
        self._web = web
        self._table, self._schema = table, schema
        self._store = None
        self._generator = generator  # object with .chat(messages, **kwargs) -> {"text": ...}

    def _vector_store(self):
        if self._store is None:
            if self._store_kind == "pgvector":
                self._store = PgVectorStore(self._embedder.dimension, table=self._table, schema=self._schema)
                self._store.ensure_schema()
            elif self._store_kind == "memory":
                self._store = MemoryVectorStore()
            else:
                raise ValueError("[bad_argument] store must be 'memory' or 'pgvector'")
        return self._store

    def _llm(self):
        if self._generator is None:
            from pegasus.utilities.inference_service import InferenceService

            self._generator = InferenceService()
        return self._generator

    def _web_utils(self):
        if self._web is None:
            from pegasus.utilities.web_utils import WebUtils

            self._web = WebUtils()
        return self._web

    @service_method(risk="write")
    def add_texts(self, texts: list[str], metadatas: list[dict] | None = None, chunk_size: int = 0,
                  chunk_overlap: int = 50) -> dict:
        """Embed and store texts. chunk_size > 0 splits each text first."""
        contents, metas = [], []
        for i, text in enumerate(texts):
            meta = (metadatas or [{}] * len(texts))[i]
            pieces = chunk_text(text, chunk_size, chunk_overlap) if chunk_size else [text]
            for j, piece in enumerate(pieces):
                contents.append(piece)
                metas.append({**meta, "chunk": j} if chunk_size else dict(meta))
        ids = self._vector_store().add(contents, self._embedder.encode(contents), metas)
        return {"added": len(ids), "ids": ids}

    @service_method(risk="write")
    def add_file(self, path: str, chunk_size: int = 500, chunk_overlap: int = 50) -> dict:
        """Chunk and index a file under the data root: text types, PDF or DOCX (Gideon's index_files)."""
        from .documents import TEXT_TYPES, extract_text

        p = paths.resolve(path, must_exist=True)
        kind = p.suffix.lower().lstrip(".") or "txt"
        if kind not in ("pdf", "docx") and kind not in TEXT_TYPES:
            kind = "txt"
        text = extract_text(p.read_bytes(), kind)["text"]
        if not text.strip():
            raise ValueError(f"[bad_argument] no text found in {p.name}")
        return self.add_texts([text], [{"source": str(p)}], chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    @service_method(risk="write")
    def add_files(self, paths_or_dir: list[str] | str, pattern: str = "*.txt", chunk_size: int = 500,
                  chunk_overlap: int = 50) -> dict:
        """Index several files (or every match in a directory); per-file errors are reported, not raised."""
        items = [paths_or_dir] if isinstance(paths_or_dir, str) else list(paths_or_dir)
        files = []
        for item in items:
            p = paths.resolve(item, must_exist=True)
            files.extend(sorted(p.glob(pattern)) if p.is_dir() else [p])
        added, errors = 0, []
        for f in files:
            try:
                added += self.add_file(str(f), chunk_size, chunk_overlap)["added"]
            except Exception as exc:
                errors.append({"path": str(f), "error": str(exc)})
        return {"files": len(files) - len(errors), "chunks_added": added, "errors": errors}

    @service_method(risk="write", open_world=True)
    def ingest_url(self, url: str, chunk_size: int = 500, chunk_overlap: int = 50, max_chars: int = 500_000) -> dict:
        """Fetch an allowlisted web page, strip it to readable text and add it to the knowledge base.

        One agent-callable step for "read this page and remember it": the
        allowlist and redirect checks of WebUtils apply.
        """
        page = self._web_utils().fetch_clean_text(url, max_chars)
        if not page["text"].strip():
            raise ValueError(f"[bad_argument] no readable text at {url}")
        meta = {"source": page["final_url"], "title": page["title"], "kind": "web"}
        added = self.add_texts([page["text"]], [meta], chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        return {"url": url, "title": page["title"], "chars": page["chars"], "truncated": page["truncated"], **added}

    @service_method(risk="read")
    def query(self, question: str, k: int = 4) -> dict:
        """Top-k passages plus a ready-to-insert context block for any chat model (Gideon's retriever)."""
        hits = self.search(question, k)
        return {"query": question, "matches": hits, "context": "\n\n".join(h["content"] for h in hits)}

    @service_method(risk="write")
    def save_index(self, path: str = "rag/memory_index.json") -> dict:
        """Write the in-memory store to a JSON file under the data root (pgvector persists by itself)."""
        store = self._vector_store()
        if not isinstance(store, MemoryVectorStore):
            raise ValueError("[bad_argument] save_index applies to the memory store; pgvector is already persistent")
        target = paths.resolve(path)
        return {"path": str(target), "passages": store.save(target)}

    @service_method(risk="write")
    def load_index(self, path: str = "rag/memory_index.json") -> dict:
        """Replace the in-memory store with a JSON file saved by save_index."""
        store = self._vector_store()
        if not isinstance(store, MemoryVectorStore):
            raise ValueError("[bad_argument] load_index applies to the memory store")
        return {"path": path, "passages": store.load(paths.resolve(path, must_exist=True))}

    @service_method(risk="read")
    def search(self, query: str, k: int = 3) -> list[dict]:
        """Top-k passages by cosine similarity."""
        return self._vector_store().search(self._embedder.encode([query])[0], k)

    @service_method(risk="read")
    def ask(self, question: str, k: int = 3, model: str = "meta-llama/Llama-3.2-3B-Instruct",
            backend: str = "local", max_new_tokens: int = 200, temperature: float = 0.05) -> dict:
        """Retrieve k passages and answer with them as context."""
        hits = self.search(question, k) if k > 0 else []
        messages = prompt_templates.rag_messages(question, [h["content"] for h in hits])
        reply = self._llm().chat(messages, model=model, backend=backend, max_new_tokens=max_new_tokens,
                                 temperature=temperature)
        return {"question": question, "answer": reply["text"], "sources": hits, "model": model}

    @service_method(risk="read")
    def count(self) -> int:
        return self._vector_store().count()

    @service_method(risk="destructive")
    def clear(self) -> int:
        """Delete every stored passage (the old example did this on every run)."""
        return self._vector_store().clear()

    @service_method(risk="read")
    def schema_sql(self, dimension: int = 384) -> list[str]:
        """DDL the pgvector store runs (CREATE EXTENSION/TABLE/INDEX), for review."""
        return PgVectorStore(dimension, table=self._table, schema=self._schema).schema_sql()
