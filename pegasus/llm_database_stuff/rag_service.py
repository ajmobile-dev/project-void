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

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

from pegasus.common import BeckService, expose, paths, service_method
from pegasus.utilities import prompt_templates

from .embeddings import DEFAULT_EMBEDDING_MODEL, Embedder, chunk_text
from .vector_stores import MemoryVectorStore, PgVectorStore


@expose
class RagService(BeckService):
    object_id = "pegasus.rag"

    def __init__(self, store: str = "memory", table: str = "llm_384_documents", schema: str = "public",
                 embedder=None, generator=None) -> None:
        super().__init__()
        self._embedder = embedder or Embedder(DEFAULT_EMBEDDING_MODEL)
        self._store_kind = store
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

    @service_method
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

    @service_method
    def add_file(self, path: str, chunk_size: int = 500, chunk_overlap: int = 50) -> dict:
        """Chunk and index a UTF-8 text file under the data root (inference_client2's TextLoader)."""
        p = paths.resolve(path, must_exist=True)
        text = p.read_text(encoding="utf-8", errors="replace")
        return self.add_texts([text], [{"source": str(p)}], chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    @service_method
    def search(self, query: str, k: int = 3) -> list[dict]:
        """Top-k passages by cosine similarity."""
        return self._vector_store().search(self._embedder.encode([query])[0], k)

    @service_method
    def ask(self, question: str, k: int = 3, model: str = "meta-llama/Llama-3.2-3B-Instruct",
            backend: str = "local", max_new_tokens: int = 200, temperature: float = 0.05) -> dict:
        """Retrieve k passages and answer with them as context."""
        hits = self.search(question, k) if k > 0 else []
        messages = prompt_templates.rag_messages(question, [h["content"] for h in hits])
        reply = self._llm().chat(messages, model=model, backend=backend, max_new_tokens=max_new_tokens,
                                 temperature=temperature)
        return {"question": question, "answer": reply["text"], "sources": hits, "model": model}

    @service_method
    def count(self) -> int:
        return self._vector_store().count()

    @service_method
    def clear(self) -> int:
        """Delete every stored passage (the old example did this on every run)."""
        return self._vector_store().clear()

    @service_method
    def schema_sql(self, dimension: int = 384) -> list[str]:
        """DDL the pgvector store runs (CREATE EXTENSION/TABLE/INDEX), for review."""
        return PgVectorStore(dimension, table=self._table, schema=self._schema).schema_sql()
