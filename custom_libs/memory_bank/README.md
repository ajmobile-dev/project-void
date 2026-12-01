# Void's memory bank

Long-term memory on PostgreSQL 18 + pgvector: chats, documents, pictures, who or which model made each record, and
second opinions on it. Everything lives in the schema `memory` of the database `void` on zeus. Other schemas are left
alone.

Author: Luther (Claude, Claude Code), 2026-11-30, for Andy.

## Embeddings instead of pictures?

Both are kept, because they do different jobs.

| | What it is for |
|---|---|
| The original (text, document, picture bytes) | What is shown to a model or a person. Nothing else can recreate it |
| The embedding (768 numbers) | Finding it by meaning, in milliseconds |
| What a model said about a picture | What goes into the prompt: text, so any model can use it |

An embedding can't be handed to Gemma in place of the picture: its own projector makes vectors for that one model
(3,840 numbers for the 12B, 2,816 for the 26B), and they change with the model. So old pictures reach the prompt as
words, and the stored original can be looked at again by a smarter model.

## Who said it: trust and reviews

- Every reply, tool call and picture or camera description carries the model that made it, asked from llama-server
  every 30 s, so a swap in the middle of a session is noticed. `memory.session_models` lists the models of a session.
- Spoken words carry the speech-to-text model that heard them (`whisper-tiny.en`).
- `memory.models.trust` (0-100) is a judgement, seeded by size; edit it.
- `memory.needs_review('claude-opus-5-5')` lists what a reviewer should look at, shakiest first, with `checks`: 1 read,
  2 double-check, 3 triple-check.
- Reviews are added, never edited, and the record itself is never changed. A person's review wins, then the most
  trusted model's. A correction replaces the text that recall shows; a dispute makes it sink.

## Writes are handed off

    caller -> local journal (fsync) -> returns
                 '-> background thread -> PostgreSQL, in order, in batches -> callback

A database that is down, slow or restarted doesn't stop a conversation; the journal is sent when it is back, also
after a broker crash. The callback starts the embedding once the row exists. Refused writes go to
`memory-journal.jsonl.rejected` with the reason. Opening a session reads, so that does need the database.

## Recall

Search by meaning and by words: similarity is the score, words and trust settle close calls. A hit needs enough similarity, or every word of the question. The
prompt gets up to `recall_k` lines under `[long-term memory ...]`, each with its date, speaker and model.

- `recall_scope`: `all` conversations (default), the same `persona`, or this `session`.
- "Erase chat history" means those lines are never recalled again. They stay in the table, as before, until
  `forget_session()` deletes them. Documents are separate: `forget_document()`.
- Older than the 12-hour prompt window is still remembered.
- Camera clips are remembered as text. Frames are not stored; pictures you share are.

## Interrupted speech

`memory.interrupted` lists every reply that was cut off: what was heard, what wasn't, and `was_revisited` (with the
reply that said it, `revisited_by`). These columns follow the entry's `meta`; change them there.

## Turning it on

In the broker's init config (or `$VOID_DATABASE`, `$VOID_EMBED_URL`, `$VOID_VISION_URL`):

    "database": "host=zeus user=void dbname=void"
    "embed_url": "http://127.0.0.1:8090"     optional: search by meaning (EmbeddingGemma-300m on llama-server)
    "vision_url": "http://127.0.0.1:8091"    optional: search pictures (SigLIP 2 base)

Without `database` the broker keeps its JSONL logs, as before. Without the embedders recall works by words, and
`MemoryBank.backfill()` adds the vectors when the broker next starts with one.

## Files

| File | What |
|---|---|
| `migrations/001_memory_bank.sql` | The schema. Applied files are never edited: add `002_...sql` |
| `migrations/002_...`, `003_...` | Recall ranking; interrupted speech |
| `db.py` | Connections, migrations |
| `provenance.py` | Model names and first-sight trust |
| `writer.py` | Write-behind with callbacks |
| `store.py` | The conversation store (`IConversationStore`) |
| `bank.py` | Documents, pictures, recall, reviews, backfill, and `BankIndexer` for the broker |
| `embedders.py` | HTTP clients for the embedding models |

Tests: `VOID_TEST_DSN="host=zeus user=void dbname=void" python -m pytest tests/memory_bank` (in a scratch database that
is dropped at the end).

## Limits

- One broker per conversation: two brokers writing the same session would collide on `seq`.
- A broker can't start while the database is unreachable.
- Vectors are 768 numbers; another size needs a migration.

## Training sets (migration 004)

`memory.provider_terms` records what each AI provider's terms say about training on its output, with the page and the date it
was read; `memory.models.terms_id` says which terms a model's output is under. Build a data set from

    SELECT * FROM memory.training_check WHERE trainable;

`memory.training_pairs` is the same filter as finished question-and-answer pairs.

Anything unknown is left out: models without terms, terms nobody could read (xAI), and everything made from dropped files. It
is a filter, not legal advice. Read the terms again, and update the row, before training.
