"""Vector stores for retrieval: PostgreSQL + pgvector, and an in-memory store.

``PgVectorStore`` generalises the RAG Postgres example in
rag_llama-3.2/_test2:

* the original connected with a hard-coded "host=0.0.0.0 dbname=root
  user=root" DSN; the DSN now comes from ``BECK_PG_DSN`` (or the libpq PG*
  variables), so no host or user name is in the code;
* it deleted every row before each run (``delete from root.llm_384_documents``);
  that is now an explicit ``clear()``;
* table and schema names are validated identifiers, and all values are bound
  parameters;
* it creates the extension, table and an HNSW cosine index on request.

``MemoryVectorStore`` replaces the LangChain + FAISS index in
inference_clients/inference_client2.py for small corpora and for tests: same
cosine top-k, no LangChain or FAISS dependency.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import json
import math
import os
import re

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def _ident(name: str) -> str:
    if not IDENT.match(name):
        raise ValueError(f"[bad_identifier] {name!r}")
    return name


def vector_literal(vec: list[float]) -> str:
    """pgvector text format '[0.1,0.2,...]'."""
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class MemoryVectorStore:
    """Small in-process store: list of (id, content, metadata, vector)."""

    def __init__(self) -> None:
        self._rows: list[tuple[int, str, dict, list[float]]] = []

    def add(self, contents: list[str], vectors: list[list[float]], metadatas: list[dict] | None = None) -> list[int]:
        metadatas = metadatas or [{} for _ in contents]
        ids = []
        for content, vec, meta in zip(contents, vectors, metadatas, strict=True):
            rid = len(self._rows) + 1
            self._rows.append((rid, content, dict(meta), list(vec)))
            ids.append(rid)
        return ids

    def search(self, vector: list[float], k: int = 3) -> list[dict]:
        scored = sorted(((cosine(vector, v), rid, c, m) for rid, c, m, v in self._rows), reverse=True)[:k]
        return [{"id": rid, "content": c, "metadata": m, "score": round(s, 6)} for s, rid, c, m in scored]

    def count(self) -> int:
        return len(self._rows)

    def clear(self) -> int:
        n = len(self._rows)
        self._rows.clear()
        return n

    # Persistence as plain JSON. Gideon's FAISS index was reloaded with
    # allow_dangerous_deserialization=True (a pickle) from a path any Pyro5
    # caller could choose, which is remote code execution; JSON cannot be.
    def save(self, path) -> int:
        import pathlib

        target = pathlib.Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"format": "pegasus-memory-vectors", "version": 1,
                       "rows": [{"id": r, "content": c, "metadata": m, "vector": vec} for r, c, m, vec in self._rows]},
                      fh)
        tmp.replace(target)
        return len(self._rows)

    def load(self, path) -> int:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("format") != "pegasus-memory-vectors":
            raise ValueError("[bad_argument] not a pegasus memory-vector file")
        self._rows = [(int(r["id"]), str(r["content"]), dict(r["metadata"]), [float(x) for x in r["vector"]])
                      for r in data["rows"]]
        return len(self._rows)


class PgVectorStore:
    """Documents with embeddings in PostgreSQL (pgvector), cosine distance (<=>)."""

    def __init__(self, dimension: int, table: str = "llm_384_documents", schema: str = "public",
                 dsn: str | None = None) -> None:
        self.dimension = int(dimension)
        self.table = _ident(table)
        self.schema = _ident(schema)
        self._dsn = dsn if dsn is not None else os.environ.get("BECK_PG_DSN", "")
        self._conn = None

    @property
    def qualified(self) -> str:
        return f'"{self.schema}"."{self.table}"'

    def connect(self):
        if self._conn is None or self._conn.closed:
            import psycopg2

            self._conn = psycopg2.connect(self._dsn)  # empty DSN = libpq PG* environment variables
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def schema_sql(self) -> list[str]:
        idx = _ident(f"{self.table}_embedding_hnsw")
        return [
            "CREATE EXTENSION IF NOT EXISTS vector",
            f'CREATE SCHEMA IF NOT EXISTS "{self.schema}"',
            f"CREATE TABLE IF NOT EXISTS {self.qualified} ("
            "id bigserial PRIMARY KEY, content text NOT NULL, metadata jsonb NOT NULL DEFAULT '{}'::jsonb, "
            f"embedding vector({self.dimension}) NOT NULL, created_at timestamptz NOT NULL DEFAULT now())",
            f'CREATE INDEX IF NOT EXISTS "{idx}" ON {self.qualified} USING hnsw (embedding vector_cosine_ops)',
        ]

    def ensure_schema(self) -> None:
        conn = self.connect()
        with conn, conn.cursor() as cur:
            for stmt in self.schema_sql():
                cur.execute(stmt)

    def add(self, contents: list[str], vectors: list[list[float]], metadatas: list[dict] | None = None) -> list[int]:
        metadatas = metadatas or [{} for _ in contents]
        conn = self.connect()
        ids = []
        with conn, conn.cursor() as cur:
            for content, vec, meta in zip(contents, vectors, metadatas, strict=True):
                if len(vec) != self.dimension:
                    raise ValueError(f"[bad_vector] expected {self.dimension} dimensions, got {len(vec)}")
                cur.execute(f"INSERT INTO {self.qualified} (content, metadata, embedding) "
                            "VALUES (%s, %s::jsonb, %s::vector) RETURNING id",
                            (content, json.dumps(meta), vector_literal(vec)))
                ids.append(cur.fetchone()[0])
        return ids

    def search(self, vector: list[float], k: int = 3) -> list[dict]:
        conn = self.connect()
        with conn, conn.cursor() as cur:
            cur.execute(f"SELECT id, content, metadata, 1 - (embedding <=> %s::vector) AS score "
                        f"FROM {self.qualified} ORDER BY embedding <=> %s::vector LIMIT %s",
                        (vector_literal(vector), vector_literal(vector), int(k)))
            return [{"id": r[0], "content": r[1], "metadata": r[2], "score": float(r[3])} for r in cur.fetchall()]

    def count(self) -> int:
        conn = self.connect()
        with conn, conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {self.qualified}")
            return int(cur.fetchone()[0])

    def clear(self) -> int:
        conn = self.connect()
        with conn, conn.cursor() as cur:
            cur.execute(f"DELETE FROM {self.qualified}")
            return cur.rowcount
