-- Project Void conversation store: PostgreSQL + pgvector schema (not used yet).
--
-- One row per record in custom_libs/conversation/model.py, column for field:
--   chat_sessions    <- SessionRecord (config is SessionConfig.to_dict())
--   chat_history     <- TimelineEntry (kind / modality / status hold the enum names)
--   chat_embeddings  <- one vector per (entry, embedding model), written by the embedding index
-- A PostgresConversationStore implements IConversationStore (store.py) over these tables; a
-- PgVectorIndex implements IVectorIndex (embeddings.py) over chat_embeddings. Nothing else changes.
--
-- Author: Luther (Claude, Claude Code), 2026-11-28.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id   text PRIMARY KEY,                  -- uuid4 hex
    persona_id   text NOT NULL,
    client_id    text NOT NULL,                     -- the device (contract D1: one conversation per device)
    config       jsonb NOT NULL,                    -- SessionConfig
    created_at   double precision NOT NULL,         -- epoch seconds, like the JSONL store
    closed_at    double precision NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS chat_sessions_open
    ON chat_sessions (persona_id, client_id, created_at DESC) WHERE closed_at = 0;

CREATE TABLE IF NOT EXISTS chat_history (
    entry_id          text PRIMARY KEY,
    session_id        text NOT NULL REFERENCES chat_sessions (session_id) ON DELETE CASCADE,
    seq               integer NOT NULL,             -- strictly increasing per session, never reused
    kind              text NOT NULL CHECK (kind IN
                        ('UTTERANCE','REPLY','PERCEPTION','DOCUMENT','TOOL_CALL','TOOL_RESULT','NOTICE')),
    modality          text NOT NULL CHECK (modality IN
                        ('TEXT','SPEECH','VIDEO','IMAGE','AUDIO','DOCUMENT','TOOL','SYSTEM')),
    actor             text NOT NULL,
    text              text NOT NULL DEFAULT '',
    status            text NOT NULL CHECK (status IN ('PENDING','COMMITTED','INTERRUPTED','FAILED')),
    observed_at       double precision NOT NULL,
    committed_at      double precision NOT NULL DEFAULT 0,
    turn_id           text NOT NULL DEFAULT '',
    context_upto_seq  integer NOT NULL DEFAULT 0,
    token_count       integer NOT NULL DEFAULT 0,
    meta              jsonb NOT NULL DEFAULT '{}'::jsonb,
    archived_at       double precision,             -- retention / clear: set instead of deleting
    UNIQUE (session_id, seq)
);
CREATE INDEX IF NOT EXISTS chat_history_active
    ON chat_history (session_id, seq) WHERE archived_at IS NULL;
CREATE INDEX IF NOT EXISTS chat_history_text_search
    ON chat_history USING gin (to_tsvector('simple', text));   -- keyword search next to vector search

-- Embeddings live in their own table, so the embedding model can change (or two can coexist) without
-- touching history. The dimension is fixed per index; 768 matches EmbeddingGemma-300m. Add another
-- column/table and index for a model with a different size.
CREATE TABLE IF NOT EXISTS chat_embeddings (
    entry_id    text NOT NULL REFERENCES chat_history (entry_id) ON DELETE CASCADE,
    session_id  text NOT NULL,
    model       text NOT NULL,                      -- e.g. 'embeddinggemma-300m'
    embedding   vector(768) NOT NULL,
    created_at  double precision NOT NULL,
    PRIMARY KEY (entry_id, model)
);
CREATE INDEX IF NOT EXISTS chat_embeddings_hnsw
    ON chat_embeddings USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chat_embeddings_session ON chat_embeddings (session_id, model);

-- Recall query used by PgVectorIndex.search (cosine similarity, newest-first tie-break):
--   SELECT h.entry_id, 1 - (e.embedding <=> $3) AS score
--     FROM chat_embeddings e JOIN chat_history h USING (entry_id)
--    WHERE e.session_id = $1 AND e.model = $2 AND h.archived_at IS NULL
--          AND h.status IN ('COMMITTED','INTERRUPTED') AND h.seq <= $4
--    ORDER BY e.embedding <=> $3, h.seq DESC
--    LIMIT $5;
