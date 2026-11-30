-- Void's memory bank, PostgreSQL 18 + pgvector. Everything lives in the schema "memory".
-- Applied once, in one transaction, by memory_bank.migrate (recorded in memory.schema_version).
--
-- Ideas it is built on:
--   * Nothing a model wrote is ever overwritten. Corrections are rows in memory.reviews.
--   * Every record a model made names that model (memory.models), with a trust score Andy can edit, so a
--     smarter model knows what to double-check.
--   * An embedding is an index, not a copy: it finds a memory but cannot recreate the text or picture it
--     came from. So the originals are kept, and vectors live in their own tables, one row per embedder.
--     Vectors from different embedders are different languages and are never compared.
--
-- Author: Luther (Claude, Claude Code), 2026-11-30. Guide: ../README.md

CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA memory;

-- =============================================================== who made it
CREATE TABLE memory.models (
    model_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL UNIQUE,               -- canonical, e.g. 'gemma-4-e4b-it-q4_0'
    family      text NOT NULL DEFAULT '',           -- 'gemma-4'
    size        text NOT NULL DEFAULT '',           -- 'e4b'
    quant       text NOT NULL DEFAULT '',           -- 'q4_0'
    file_name   text NOT NULL DEFAULT '',           -- as llama-server reported it
    trust       smallint NOT NULL DEFAULT 10 CHECK (trust BETWEEN 0 AND 100),
    notes       text NOT NULL DEFAULT '',
    first_seen  timestamptz NOT NULL DEFAULT now()
);
COMMENT ON COLUMN memory.models.trust IS
    'A judgement, not a measurement: 0-100, how much to believe this model. Edit freely.';

-- =============================================================== conversations
CREATE TABLE memory.sessions (                      -- SessionRecord
    session_id   text PRIMARY KEY,
    persona_id   text NOT NULL,
    client_id    text NOT NULL,                     -- the device
    config       jsonb NOT NULL,
    created_at   double precision NOT NULL,         -- epoch seconds, as everywhere in the framework
    closed_at    double precision NOT NULL DEFAULT 0,
    model_id     integer REFERENCES memory.models   -- the model in use when the session was opened
);
CREATE INDEX sessions_open ON memory.sessions (persona_id, client_id, created_at DESC) WHERE closed_at = 0;

CREATE TABLE memory.entries (                       -- TimelineEntry
    entry_id          text PRIMARY KEY,
    session_id        text NOT NULL REFERENCES memory.sessions ON DELETE CASCADE,
    seq               integer NOT NULL,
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
    meta              jsonb NOT NULL DEFAULT '{}',
    model_id          integer REFERENCES memory.models,   -- NULL: a person or a plain event
    archived_at       double precision,
    archive_reason    text CHECK (archive_reason IN ('retention','cleared')),
    tsv               tsvector GENERATED ALWAYS AS (to_tsvector('english', left(text, 200000))) STORED,
    UNIQUE (session_id, seq),
    CHECK ((archived_at IS NULL) = (archive_reason IS NULL))
);
COMMENT ON COLUMN memory.entries.archive_reason IS
    'retention: older than the prompt window, still remembered. cleared: someone said to erase it, never recalled.';
CREATE INDEX entries_active ON memory.entries (session_id, seq) WHERE archived_at IS NULL;
CREATE INDEX entries_tsv    ON memory.entries USING gin (tsv);
CREATE INDEX entries_model  ON memory.entries (model_id) WHERE model_id IS NOT NULL;

-- =============================================================== documents
CREATE TABLE memory.documents (
    document_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sha256       text NOT NULL UNIQUE,              -- of the text: the same document is stored once
    filename     text NOT NULL,
    mime         text NOT NULL DEFAULT 'text/plain',
    text         text NOT NULL,
    shared_by    text NOT NULL DEFAULT '',
    session_id   text REFERENCES memory.sessions ON DELETE SET NULL,
    meta         jsonb NOT NULL DEFAULT '{}',
    created_at   double precision NOT NULL
);
CREATE TABLE memory.chunks (
    chunk_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id  bigint NOT NULL REFERENCES memory.documents ON DELETE CASCADE,
    ordinal      integer NOT NULL,
    char_start   integer NOT NULL,                  -- text = substr(document, char_start + 1, length)
    text         text NOT NULL,
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('english', left(text, 200000))) STORED,
    UNIQUE (document_id, ordinal)
);
CREATE INDEX chunks_tsv ON memory.chunks USING gin (tsv);

-- =============================================================== images
CREATE TABLE memory.images (
    image_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sha256       text NOT NULL UNIQUE,              -- of the bytes: the same picture is stored once
    mime         text NOT NULL,
    width        integer NOT NULL DEFAULT 0,
    height       integer NOT NULL DEFAULT 0,
    bytes        bytea NOT NULL,
    created_at   double precision NOT NULL
);
ALTER TABLE memory.images ALTER COLUMN bytes SET STORAGE EXTERNAL;  -- already compressed
CREATE TABLE memory.image_notes (                   -- what was said about a picture, each time, by which model
    entry_id     text PRIMARY KEY REFERENCES memory.entries ON DELETE CASCADE,
    image_id     bigint NOT NULL REFERENCES memory.images ON DELETE CASCADE
);
CREATE INDEX image_notes_image ON memory.image_notes (image_id);

-- =============================================================== embeddings
CREATE TABLE memory.embedders (
    embedder_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name         text NOT NULL UNIQUE,              -- 'embeddinggemma-300m', 'siglip2-base-patch16-224'
    space        text NOT NULL CHECK (space IN ('text','vision')),
    dims         integer NOT NULL CHECK (dims = 768)
);
CREATE TABLE memory.entry_vectors (
    entry_id     text NOT NULL REFERENCES memory.entries ON DELETE CASCADE,
    embedder_id  integer NOT NULL REFERENCES memory.embedders ON DELETE CASCADE,
    v            vector(768) NOT NULL,
    PRIMARY KEY (entry_id, embedder_id)
);
CREATE TABLE memory.chunk_vectors (
    chunk_id     bigint NOT NULL REFERENCES memory.chunks ON DELETE CASCADE,
    embedder_id  integer NOT NULL REFERENCES memory.embedders ON DELETE CASCADE,
    v            vector(768) NOT NULL,
    PRIMARY KEY (chunk_id, embedder_id)
);
CREATE TABLE memory.image_vectors (                 -- of the picture itself, for "find pictures like this / of ..."
    image_id     bigint NOT NULL REFERENCES memory.images ON DELETE CASCADE,
    embedder_id  integer NOT NULL REFERENCES memory.embedders ON DELETE CASCADE,
    v            vector(768) NOT NULL,
    PRIMARY KEY (image_id, embedder_id)
);
CREATE INDEX entry_vectors_hnsw ON memory.entry_vectors USING hnsw (v vector_cosine_ops);
CREATE INDEX chunk_vectors_hnsw ON memory.chunk_vectors USING hnsw (v vector_cosine_ops);
CREATE INDEX image_vectors_hnsw ON memory.image_vectors USING hnsw (v vector_cosine_ops);

-- =============================================================== reviews
CREATE TABLE memory.reviews (                       -- append-only: a second opinion, never an edit
    review_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entry_id     text NOT NULL REFERENCES memory.entries ON DELETE CASCADE,
    reviewer_id  integer REFERENCES memory.models,  -- NULL: a person, see reviewed_by
    reviewed_by  text NOT NULL DEFAULT '',
    verdict      text NOT NULL CHECK (verdict IN ('confirmed','corrected','disputed','unsure')),
    correction   text NOT NULL DEFAULT '',
    note         text NOT NULL DEFAULT '',
    created_at   timestamptz NOT NULL DEFAULT now(),
    CHECK (reviewer_id IS NOT NULL OR reviewed_by <> ''),
    CHECK ((verdict = 'corrected') = (correction <> ''))
);
CREATE INDEX reviews_entry ON memory.reviews (entry_id);

CREATE FUNCTION memory.reviews_are_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'memory.reviews is append-only: add another review instead';
END $$;
CREATE TRIGGER reviews_no_update BEFORE UPDATE ON memory.reviews
    FOR EACH ROW EXECUTE FUNCTION memory.reviews_are_append_only();

-- The review that counts: a person's first, then the most trusted model's, then the newest.
CREATE VIEW memory.standing_reviews AS
SELECT DISTINCT ON (r.entry_id) r.entry_id, r.review_id, r.verdict, r.correction, r.note, r.created_at,
       coalesce(m.name, r.reviewed_by) AS reviewer, coalesce(m.trust, 100) AS reviewer_trust
  FROM memory.reviews r LEFT JOIN memory.models m ON m.model_id = r.reviewer_id
 WHERE r.verdict <> 'unsure'
 ORDER BY r.entry_id, (r.reviewer_id IS NULL) DESC, coalesce(m.trust, 100) DESC, r.review_id DESC;

-- Which models took part in each session (computed, so it can't go stale).
CREATE VIEW memory.session_models AS
SELECT e.session_id, m.model_id, m.name AS model, m.trust, count(*) AS records,
       to_timestamp(min(e.observed_at)) AS first_used, to_timestamp(max(e.observed_at)) AS last_used
  FROM memory.entries e JOIN memory.models m USING (model_id)
 GROUP BY e.session_id, m.model_id;

-- What a reviewer should look at: records by less trusted models, not yet reviewed by a person or by a
-- model at least as trusted as this one. checks: how hard to look (1 = read, 2 = double-check, 3 = triple-check).
CREATE FUNCTION memory.needs_review(p_reviewer text, p_limit integer DEFAULT 50)
RETURNS TABLE (entry_id text, session_id text, kind text, at timestamptz, text text,
               model text, trust smallint, checks integer)
LANGUAGE sql STABLE AS $$
    SELECT e.entry_id, e.session_id, e.kind, to_timestamp(e.observed_at), e.text, m.name, m.trust,
           CASE WHEN me.trust - m.trust >= 40 THEN 3 WHEN me.trust - m.trust >= 15 THEN 2 ELSE 1 END
      FROM memory.models me
      JOIN memory.models m ON m.trust < me.trust
      JOIN memory.entries e ON e.model_id = m.model_id
     WHERE me.name = p_reviewer AND e.status IN ('COMMITTED','INTERRUPTED') AND e.text <> ''
       AND e.archive_reason IS DISTINCT FROM 'cleared'
       AND NOT EXISTS (SELECT 1 FROM memory.reviews r LEFT JOIN memory.models rm ON rm.model_id = r.reviewer_id
                        WHERE r.entry_id = e.entry_id AND (r.reviewer_id IS NULL OR rm.trust >= me.trust))
     ORDER BY me.trust - m.trust DESC, e.observed_at DESC
     LIMIT p_limit
$$;

-- =============================================================== recall
-- Meaning (vectors) and words (full text) are searched separately and merged by rank (reciprocal rank
-- fusion). p_vec may be NULL (embedder down): words alone still work. A hit needs enough similarity, or
-- every word of the question. Cleared entries, failed replies and disputed-away text never surface as fact:
-- a correction replaces the text shown, and each row says who made it and who checked it.
CREATE FUNCTION memory.recall(
    p_text text, p_vec vector(768), p_embedder text, p_k integer DEFAULT 5, p_min_score real DEFAULT 0.35,
    p_exclude text[] DEFAULT '{}', p_persona text DEFAULT NULL, p_session text DEFAULT NULL)
RETURNS TABLE (source text, id text, session_id text, actor text, at double precision, text text,
               score double precision, similarity double precision, model text, trust smallint,
               verdict text, reviewer text)
LANGUAGE sql STABLE
SET hnsw.iterative_scan = 'relaxed_order'
AS $$
WITH q AS (
    SELECT plainto_tsquery('english', coalesce(p_text, '')) AS every_word,
           replace(plainto_tsquery('english', coalesce(p_text, ''))::text, ' & ', ' | ')::tsquery AS any_word,
           (SELECT embedder_id FROM memory.embedders WHERE name = p_embedder AND space = 'text') AS emb
),
ok AS (
    SELECT e.entry_id FROM memory.entries e JOIN memory.sessions s USING (session_id)
     WHERE e.status IN ('COMMITTED','INTERRUPTED') AND e.text <> '' AND e.kind <> 'TOOL_CALL'
       AND e.archive_reason IS DISTINCT FROM 'cleared' AND e.entry_id <> ALL (p_exclude)
       AND (p_persona IS NULL OR s.persona_id = p_persona) AND (p_session IS NULL OR s.session_id = p_session)
),
ev AS (
    SELECT 'entry' AS source, v.entry_id AS id, 1 - (v.v <=> p_vec) AS sim
      FROM memory.entry_vectors v, q
     WHERE p_vec IS NOT NULL AND v.embedder_id = q.emb AND v.entry_id IN (SELECT entry_id FROM ok)
     ORDER BY v.v <=> p_vec LIMIT 60
),
cv AS (
    SELECT 'document' AS source, v.chunk_id::text AS id, 1 - (v.v <=> p_vec) AS sim
      FROM memory.chunk_vectors v, q
     WHERE p_vec IS NOT NULL AND v.embedder_id = q.emb AND p_session IS NULL
     ORDER BY v.v <=> p_vec LIMIT 60
),
vec AS (SELECT u.*, row_number() OVER (ORDER BY sim DESC, id) AS r FROM (TABLE ev UNION ALL TABLE cv) u),
words AS (
    SELECT u.*, row_number() OVER (ORDER BY rank DESC, id) AS r FROM (
        (SELECT 'entry' AS source, e.entry_id AS id, ts_rank_cd(e.tsv, q.any_word) AS rank, e.tsv @@ q.every_word AS every
           FROM memory.entries e, q WHERE e.tsv @@ q.any_word AND e.entry_id IN (SELECT entry_id FROM ok)
          ORDER BY 3 DESC LIMIT 60)
        UNION ALL
        (SELECT 'document', c.chunk_id::text, ts_rank_cd(c.tsv, q.any_word), c.tsv @@ q.every_word
           FROM memory.chunks c, q WHERE c.tsv @@ q.any_word AND p_session IS NULL
          ORDER BY 3 DESC LIMIT 60)) u
),
hits AS (
    SELECT coalesce(v.source, w.source) AS source, coalesce(v.id, w.id) AS id, v.sim,
           coalesce(1.0 / (60 + v.r), 0) + coalesce(1.0 / (60 + w.r), 0) AS rrf
      FROM vec v FULL JOIN words w ON w.source = v.source AND w.id = v.id
     WHERE coalesce(v.sim, 0) >= p_min_score OR coalesce(w.every, false)
),
shown AS (
    SELECT h.source, h.id, e.session_id, e.actor, e.observed_at AS at,
           CASE WHEN s.verdict = 'corrected' THEN s.correction ELSE e.text END AS text,
           h.rrf * (0.7 + 0.3 * coalesce(m.trust, 100) / 100.0)
                 * CASE WHEN s.verdict = 'disputed' THEN 0.3 ELSE 1 END
                 * CASE WHEN e.kind = 'PERCEPTION' AND e.modality = 'VIDEO' THEN 0.85 ELSE 1 END AS score,
           h.sim, m.name AS model, m.trust, s.verdict, s.reviewer
      FROM hits h JOIN memory.entries e ON h.source = 'entry' AND e.entry_id = h.id
      LEFT JOIN memory.models m USING (model_id)
      LEFT JOIN memory.standing_reviews s ON s.entry_id = e.entry_id
    UNION ALL
    SELECT h.source, h.id, d.session_id, d.filename, d.created_at, c.text, h.rrf, h.sim, NULL, NULL, NULL, NULL
      FROM hits h JOIN memory.chunks c ON h.source = 'document' AND c.chunk_id::text = h.id
      JOIN memory.documents d USING (document_id)
)
SELECT source, id, session_id, actor, at, text, score::double precision, sim, model, trust, verdict, reviewer
  FROM shown ORDER BY score DESC, at DESC LIMIT p_k
$$;

-- Pictures by meaning: p_vec is a vision-space vector of a description or of another picture.
CREATE FUNCTION memory.find_images(p_vec vector(768), p_embedder text, p_k integer DEFAULT 5)
RETURNS TABLE (image_id bigint, similarity double precision, mime text, created_at double precision, notes text[])
LANGUAGE sql STABLE
SET hnsw.iterative_scan = 'relaxed_order'
AS $$
    SELECT i.image_id, 1 - (v.v <=> p_vec), i.mime, i.created_at,
           ARRAY(SELECT e.text FROM memory.image_notes n JOIN memory.entries e USING (entry_id)
                  WHERE n.image_id = i.image_id AND e.archive_reason IS DISTINCT FROM 'cleared' ORDER BY e.observed_at)
      FROM memory.image_vectors v JOIN memory.images i USING (image_id)
     WHERE v.embedder_id = (SELECT embedder_id FROM memory.embedders WHERE name = p_embedder AND space = 'vision')
       AND EXISTS (SELECT 1 FROM memory.image_notes n JOIN memory.entries e USING (entry_id)
                    WHERE n.image_id = i.image_id AND e.archive_reason IS DISTINCT FROM 'cleared')
     ORDER BY v.v <=> p_vec LIMIT p_k
$$;

-- =============================================================== starting trust (edit freely)
INSERT INTO memory.models (name, family, size, quant, trust, notes) VALUES
    ('gemma-4-e2b-it-q4_0', 'gemma-4', 'e2b', 'q4_0', 20, 'seeded; harness 31/33 on the Mac, misses were accuracy'),
    ('gemma-4-e4b-it-q4_0', 'gemma-4', 'e4b', 'q4_0', 35, 'seeded; harness 33/33 on the Mac'),
    ('gemma-4-12b-it-q4_0', 'gemma-4', '12b', 'q4_0', 55, 'seeded'),
    ('gemma-4-26b-it-q4_0', 'gemma-4', '26b', 'q4_0', 65, 'seeded'),
    ('gemma-4-31b-it-q4_0', 'gemma-4', '31b', 'q4_0', 75, 'seeded'),
    ('claude-opus-5-5',     'claude',  'opus', '',    90, 'seeded; reviewer');
