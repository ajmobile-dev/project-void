-- pgvector schema for RagService / PgVectorStore (Beck, 2026-11-26).
-- Replaces the table the rag_llama-3.2/_test2 example expected to exist:
--   root.llm_384_documents (content, embedding)
-- 384 = all-MiniLM-L6-v2 embedding size. Change it if you change the model.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS public.llm_384_documents (
    id         bigserial PRIMARY KEY,
    content    text        NOT NULL,
    metadata   jsonb       NOT NULL DEFAULT '{}'::jsonb,
    embedding  vector(384) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Cosine-distance index for "ORDER BY embedding <=> $1 LIMIT k".
CREATE INDEX IF NOT EXISTS llm_384_documents_embedding_hnsw
    ON public.llm_384_documents USING hnsw (embedding vector_cosine_ops);

-- Nearest passages to a query vector (what PgVectorStore.search runs):
-- SELECT id, content, metadata, 1 - (embedding <=> $1::vector) AS score
--   FROM public.llm_384_documents
--  ORDER BY embedding <=> $1::vector
--  LIMIT 3;
