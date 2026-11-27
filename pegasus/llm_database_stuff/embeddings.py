"""Embedding model wrapper (sentence-transformers all-MiniLM-L6-v2 by default, 384 dimensions).

Both RAG examples used this model: rag_llama-3.2/_test2 through
SentenceTransformer and inference_clients/inference_client2.py through
LangChain's HuggingFaceEmbeddings.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import os
import threading

DEFAULT_EMBEDDING_MODEL = os.environ.get("BECK_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")


class Embedder:
    """Lazy SentenceTransformer. Any object with ``encode(list[str]) -> list[list[float]]``
    and a ``dimension`` attribute can stand in for it (the tests use a fake)."""

    def __init__(self, model_name: str = DEFAULT_EMBEDDING_MODEL) -> None:
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(self.model_name)
            return self._model

    @property
    def dimension(self) -> int:
        model = self._load()
        getter = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
        return int(getter())

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors = self._load().encode(list(texts), normalize_embeddings=True)
        return [list(map(float, v)) for v in vectors]


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> list[str]:
    """Character chunks on whitespace boundaries (stands in for RecursiveCharacterTextSplitter(500, 50))."""
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("[bad_argument] need chunk_size > overlap >= 0")
    text = " ".join(text.split())
    chunks, start = [], 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        if end < len(text):
            space = text.rfind(" ", start + 1, end)
            if space > start + overlap:
                end = space
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks
