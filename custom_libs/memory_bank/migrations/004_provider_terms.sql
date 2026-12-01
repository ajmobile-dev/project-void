-- What each AI provider's terms say about training models on its output (Andy, 2026-12-01), so a data set can be built
-- from what is allowed and nothing else. A summary to filter by, not legal advice: read the terms again before training.
--
-- Anything unknown counts as not allowed: a model without terms, terms nobody could read, and files people dropped
-- (a dropped file may be another AI's output, as update-argon.json was).
--
-- Author: Luther (Claude, Claude Code), 2026-12-01.

CREATE TABLE memory.provider_terms (
    terms_id       integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider       text NOT NULL,
    service        text NOT NULL,                     -- which product the terms cover
    training_rule  text NOT NULL CHECK (training_rule IN
                     ('allowed', 'conditions', 'no_competing_models', 'no_model_training', 'unknown')),
    summary        text NOT NULL DEFAULT '',
    output_owner   text NOT NULL DEFAULT '',
    url            text NOT NULL,
    effective      date,                              -- the date on the page; NULL: not seen
    read_on        date,                              -- NULL: never read at the source
    UNIQUE (provider, service),
    CHECK (training_rule <> 'allowed' OR read_on IS NOT NULL)      -- nothing is allowed on hearsay
);
COMMENT ON COLUMN memory.provider_terms.training_rule IS
    'allowed: no restriction found. conditions: allowed, with duties. no_competing_models: not for models that compete '
    'with the provider. no_model_training: not for developing models at all. unknown: not read.';

INSERT INTO memory.provider_terms (provider, service, training_rule, summary, output_owner, url, effective, read_on) VALUES
('anthropic', 'claude.ai and apps (consumer)', 'no_competing_models',
 'Not for developing competing products, training AI models included. No bots or scripts without an API key.',
 'user', 'https://www.anthropic.com/legal/consumer-terms', '2025-10-08', '2026-12-01'),
('anthropic', 'API (commercial)', 'no_competing_models',
 'Not for a competing product or training competing models, unless Anthropic expressly approves.',
 'customer', 'https://www.anthropic.com/legal/commercial-terms', '2025-06-17', '2026-12-01'),
('openai', 'ChatGPT (terms of use)', 'no_competing_models',
 'Output may not be used to develop models that compete with OpenAI; no automatic extraction of output.',
 'user', 'https://openai.com/policies/row-terms-of-use/', '2026-01-01', '2026-12-01'),
('openai', 'API and business (services agreement)', 'no_competing_models',
 'Same rule (3.3e), with a Permitted Exception whose definition was read only as a summary: check it before relying on it.',
 'customer', 'https://openai.com/policies/services-agreement/', '2026-01-01', '2026-12-01'),
('google', 'Gemini and other Google services (consumer)', 'no_model_training',
 'AI-generated content may not be used to develop machine learning models or related AI technology.',
 '', 'https://policies.google.com/terms', '2026-07-30', '2026-12-01'),
('google', 'Gemini API', 'no_competing_models',
 'Not for models that compete with the services; no replicating models; results of Search grounding may not be trained on.',
 'google claims no ownership', 'https://ai.google.dev/gemini-api/terms', '2026-03-23', '2026-12-01'),
('google', 'Gemma 4 (open weights)', 'allowed',
 'Apache 2.0 according to Google; the licence text limits neither fine-tuning nor training on output. Google''s separate '
 'Gemma 4 licence and prohibited-use pages were not read.',
 '', 'https://opensource.googleblog.com/2026/03/gemma-4-expanding-the-gemmaverse-with-apache-20.html', '2026-04-02', '2026-12-01'),
('google', 'Gemma before 4 (Gemma terms)', 'conditions',
 'A model trained on its output is a Model Derivative: pass on the use restrictions, the agreement and notices.',
 'google claims no rights', 'https://ai.google.dev/gemma/terms', '2026-04-01', '2026-12-01'),
('xai', 'Grok (consumer)', 'unknown', 'The page refused automated reading (403). Read it by hand.',
 '', 'https://x.ai/legal/terms-of-service', NULL, NULL),
('xai', 'Grok API (enterprise)', 'unknown', 'The page refused automated reading (403). Read it by hand.',
 '', 'https://x.ai/legal/terms-of-service-enterprise', NULL, NULL);

ALTER TABLE memory.models ADD COLUMN terms_id integer REFERENCES memory.provider_terms;
COMMENT ON COLUMN memory.models.terms_id IS 'The terms its output is under. NULL: not known, so not to be trained on.';

-- The same model can be reached under different terms (an app or an API), so only open weights are filled in by
-- themselves. Set the others by hand.
CREATE FUNCTION memory.default_terms() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.terms_id IS NULL AND NEW.family = 'gemma-4' THEN
        SELECT terms_id INTO NEW.terms_id FROM memory.provider_terms
         WHERE provider = 'google' AND service = 'Gemma 4 (open weights)';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER models_terms BEFORE INSERT ON memory.models FOR EACH ROW EXECUTE FUNCTION memory.default_terms();

UPDATE memory.models SET terms_id = (SELECT terms_id FROM memory.provider_terms WHERE service = 'Gemma 4 (open weights)')
 WHERE family = 'gemma-4';

-- Every entry, and whether it may go into a training set: SELECT * FROM memory.training_check WHERE trainable;
CREATE VIEW memory.training_check AS
SELECT x.*, x.reason = '' AS trainable
  FROM (SELECT e.entry_id, e.session_id, e.seq, e.kind, e.modality, e.actor, e.text, e.status, m.name AS model,
               t.provider, t.service, t.training_rule,
               CASE WHEN e.archive_reason = 'cleared' THEN 'someone asked to erase it'
                    WHEN e.status NOT IN ('COMMITTED', 'INTERRUPTED') THEN 'not finished'
                    WHEN btrim(e.text) = '' THEN 'empty'
                    WHEN e.kind NOT IN ('UTTERANCE', 'REPLY', 'PERCEPTION') THEN 'not conversation'
                    WHEN e.modality = 'DOCUMENT' THEN 'made from a file someone shared'
                    WHEN e.kind = 'UTTERANCE' THEN ''           -- a person's words (the model only wrote them down)
                    WHEN m.model_id IS NULL THEN 'model not recorded'
                    WHEN t.terms_id IS NULL THEN 'terms not recorded for ' || m.name
                    WHEN t.training_rule <> 'allowed' THEN t.provider || ', ' || t.service || ': ' || t.training_rule
                    ELSE '' END AS reason
          FROM memory.entries e
          LEFT JOIN memory.models m ON m.model_id = e.model_id
          LEFT JOIN memory.provider_terms t ON t.terms_id = m.terms_id) x;
COMMENT ON VIEW memory.training_check IS
    'Whose words an utterance really was (a TV, a guest) is not checked, nor what a reply may have quoted from a file.';

-- Only what is allowed, as question and answer: what was said, and the finished reply to it. The rules are decided here, in
-- SQL; no model is asked to judge them.
CREATE VIEW memory.training_pairs AS
SELECT u.session_id, u.seq, u.actor AS asked_by, u.text AS prompt, r.text AS response, r.model, r.provider, r.service
  FROM memory.training_check r
  JOIN memory.entries re ON re.entry_id = r.entry_id
  JOIN memory.entries ue ON ue.session_id = re.session_id AND ue.turn_id = re.turn_id AND ue.turn_id <> '' AND ue.kind = 'UTTERANCE'
  JOIN memory.training_check u ON u.entry_id = ue.entry_id
 WHERE r.kind = 'REPLY' AND r.status = 'COMMITTED' AND r.trainable AND u.trainable;
