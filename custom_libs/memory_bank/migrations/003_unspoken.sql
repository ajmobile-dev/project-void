-- What a reply was going to say when it was interrupted (Andy, 2026-11-30): kept, searchable, always labelled as never
-- said aloud (recall source 'unspoken'), and flagged was_revisited once a later reply has really said it.
-- The session writes these into the entry's meta; the columns follow it, so they can't disagree.
--
-- Author: Luther (Claude, Claude Code), 2026-11-30.

ALTER TABLE memory.entries
    ADD COLUMN unspoken text GENERATED ALWAYS AS (coalesce(meta ->> 'unspoken', '')) STORED,
    ADD COLUMN was_revisited boolean GENERATED ALWAYS AS      -- NULL: nothing was left unsaid
        (CASE WHEN coalesce(meta ->> 'unspoken', '') <> '' THEN meta @> '{"was_revisited": true}'::jsonb END) STORED,
    ADD COLUMN revisited_by text GENERATED ALWAYS AS (nullif(meta ->> 'revisited_by', '')) STORED,    -- the reply's entry_id
    ADD COLUMN unspoken_tsv tsvector GENERATED ALWAYS AS
        (to_tsvector('english', left(coalesce(meta ->> 'unspoken', ''), 200000))) STORED;
CREATE INDEX entries_unspoken ON memory.entries USING gin (unspoken_tsv) WHERE unspoken <> '';
CREATE INDEX entries_to_revisit ON memory.entries (observed_at DESC) WHERE was_revisited = false;

-- Everything that was cut off: what was said, what wasn't, and whether it has been said since.
CREATE VIEW memory.interrupted AS
SELECT e.entry_id, e.session_id, s.persona_id, s.client_id, e.actor, e.observed_at AS at, e.text AS spoken, e.unspoken,
       e.was_revisited, e.revisited_by, m.name AS model, m.trust
  FROM memory.entries e JOIN memory.sessions s USING (session_id) LEFT JOIN memory.models m ON m.model_id = e.model_id
 WHERE e.status = 'INTERRUPTED' AND e.unspoken <> '' AND e.archive_reason IS DISTINCT FROM 'cleared';

CREATE TABLE memory.unspoken_vectors (
    entry_id     text NOT NULL REFERENCES memory.entries ON DELETE CASCADE,
    embedder_id  integer NOT NULL REFERENCES memory.embedders ON DELETE CASCADE,
    v            vector(768) NOT NULL,
    PRIMARY KEY (entry_id, embedder_id)
);
CREATE INDEX unspoken_vectors_hnsw ON memory.unspoken_vectors USING hnsw (v vector_cosine_ops);

CREATE OR REPLACE FUNCTION memory.recall(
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
cut AS (        -- still to be revisited; p_exclude names them as 'u:<entry_id>' (their spoken part is excluded separately)
    SELECT e.entry_id FROM memory.entries e JOIN memory.sessions s USING (session_id)
     WHERE e.status = 'INTERRUPTED' AND e.was_revisited = false AND e.archive_reason IS DISTINCT FROM 'cleared'
       AND 'u:' || e.entry_id <> ALL (p_exclude)
       AND (p_persona IS NULL OR s.persona_id = p_persona) AND (p_session IS NULL OR s.session_id = p_session)
),
uv AS (
    SELECT 'unspoken' AS source, v.entry_id AS id, 1 - (v.v <=> p_vec) AS sim
      FROM memory.unspoken_vectors v, q
     WHERE p_vec IS NOT NULL AND v.embedder_id = q.emb AND v.entry_id IN (SELECT entry_id FROM cut)
     ORDER BY v.v <=> p_vec LIMIT 60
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
vec AS (SELECT u.*, row_number() OVER (ORDER BY sim DESC, id) AS r FROM (TABLE ev UNION ALL TABLE cv UNION ALL TABLE uv) u),
words AS (
    SELECT u.*, row_number() OVER (ORDER BY rank DESC, id) AS r FROM (
        (SELECT 'entry' AS source, e.entry_id AS id, ts_rank_cd(e.tsv, q.any_word) AS rank, e.tsv @@ q.every_word AS every
           FROM memory.entries e, q WHERE e.tsv @@ q.any_word AND e.entry_id IN (SELECT entry_id FROM ok)
          ORDER BY 3 DESC LIMIT 60)
        UNION ALL
        (SELECT 'unspoken', e.entry_id, ts_rank_cd(e.unspoken_tsv, q.any_word), e.unspoken_tsv @@ q.every_word
           FROM memory.entries e, q WHERE e.unspoken_tsv @@ q.any_word AND e.entry_id IN (SELECT entry_id FROM cut)
          ORDER BY 3 DESC LIMIT 60)
        UNION ALL
        (SELECT 'document', c.chunk_id::text, ts_rank_cd(c.tsv, q.any_word), c.tsv @@ q.every_word
           FROM memory.chunks c, q WHERE c.tsv @@ q.any_word AND p_session IS NULL
          ORDER BY 3 DESC LIMIT 60)) u
),
hits AS (
    SELECT coalesce(v.source, w.source) AS source, coalesce(v.id, w.id) AS id, v.sim,
           coalesce(v.sim, 0) + CASE WHEN w.every THEN 0.15 ELSE 0 END + coalesce(0.02 / w.r, 0) AS base
      FROM vec v FULL JOIN words w ON w.source = v.source AND w.id = v.id
     WHERE coalesce(v.sim, 0) >= p_min_score OR coalesce(w.every, false)
),
shown AS (
    SELECT h.source, h.id, e.session_id, e.actor, e.observed_at AS at,
           CASE WHEN s.verdict = 'corrected' THEN s.correction ELSE e.text END AS text,
           h.base + 0.04 * coalesce(m.trust, 100) / 100.0
                  - CASE WHEN s.verdict = 'disputed' THEN 0.25 ELSE 0 END
                  - CASE WHEN e.kind = 'PERCEPTION' AND e.modality = 'VIDEO' THEN 0.03 ELSE 0 END AS score,
           h.sim, m.name AS model, m.trust, s.verdict, s.reviewer
      FROM hits h JOIN memory.entries e ON h.source = 'entry' AND e.entry_id = h.id
      LEFT JOIN memory.models m USING (model_id)
      LEFT JOIN memory.standing_reviews s ON s.entry_id = e.entry_id
    UNION ALL
    SELECT h.source, h.id, e.session_id, e.actor, e.observed_at, e.unspoken,
           h.base + 0.04 * coalesce(m.trust, 100) / 100.0, h.sim, m.name, m.trust, NULL, NULL
      FROM hits h JOIN memory.entries e ON h.source = 'unspoken' AND e.entry_id = h.id
      LEFT JOIN memory.models m USING (model_id)
    UNION ALL
    SELECT h.source, h.id, d.session_id, d.filename, d.created_at, c.text, h.base + 0.04, h.sim, NULL, NULL, NULL, NULL
      FROM hits h JOIN memory.chunks c ON h.source = 'document' AND c.chunk_id::text = h.id
      JOIN memory.documents d USING (document_id)
)
SELECT source, id, session_id, actor, at, text, score::double precision, sim, model, trust, verdict, reviewer
  FROM shown ORDER BY score DESC, at DESC LIMIT p_k
$$;
