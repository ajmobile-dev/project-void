# Conversation framework (`custom_libs/conversation`)

Server-side chat sessions: the chat history is its own object, kept by the broker, one per conversation,
and fed back into every inference. Built 2026-11-28 by Luther from Jules's agreed design
(`docs/architecture/2026-11-25-conversation-session.md`, build items 1–7) and Sam's contract
(`docs/contracts/backend-contract.md` §3).

## What it does

- **One session per conversation.** A session is keyed by persona and device (contract D1). It keeps a
  timeline of everything that happened, in commit order (`seq`). Clients send only the new input. They no longer
  keep, save or send history.
- **Everything the model should know is an entry:**

  | Kind | Written by | Shown to the model as |
  |---|---|---|
  | `UTTERANCE` | `submit_text`, `submit_audio`, `submit_tool_request` | `[Andy 14:02:11] what's on today?` |
  | `REPLY` | every speaking turn | the assistant's message (`... [interrupted]` after a barge-in) |
  | `PERCEPTION` | `submit_video`, `submit_image`, document summaries | `[perception camera 14:02:30] Andy sat down at the desk.` |
  | `DOCUMENT` | `submit_document` (the body goes to the Context Bank) | `[document 14:03:00] Andy shared notes.txt (412 tokens, in the Context Bank).` |
  | `TOOL_CALL` / `TOOL_RESULT` | `submit_tool_request` | ``Executed `utils.get_the_time({})`.`` / `[tool result utils.get_the_time success] {...}` |
  | `NOTICE` | `add_event`, `set_traits`, `set_facts`, proactive turns | `[notice system 14:04:12] The front door opened.` |

  `add_event` is the hook for any system or user event: a door sensor, a timer, a voice-ID match, PresenceTracker
  arrivals, a setting changed in the UI.
- **The prompt is built from the timeline** (`assembler.py`):
  - message 1 is the persona, the standing `facts` and the traits, with no timestamp, so llama-server's prompt
    cache reuses it on every call;
  - then the history, as alternating user and assistant messages;
  - then the current time, the scene, any recalled memories and the new input, with its media.
  `Gemma4Server.prepare_budgeted_payload` trims the oldest whole turns to fit.
- **Two lanes at once:**
  - *Speaking:* one reply at a time, streamed sentence by sentence for TTS, with barge-in (`interrupt`) and a
    deadline.
  - *Perceiving:* one camera or image description at a time. Extra video is dropped, not queued.
  Neither lane blocks the other.
- **Oversized input is condensed** (`condense.py`):
  - a message bigger than half the context, or a persona bigger than 35% of it, is streamlined by the model,
    map-reduce style;
  - it keeps every instruction and its intended effect;
  - the timeline keeps the original, and a condensed persona is cached so the cache prefix stays stable.
  - Live: 8,871 tokens became 102, and the answer survived.
- **Crash-safe and restart-safe:**
  - an append-only, fsynced JSONL log per session in `/python/data/conversations/` (`$VOID_DATA_DIR`, or
    `conversation_dir` in the init config);
  - a reply that was being generated when the broker died comes back `FAILED`, and `FAILED` replies are never
    shown to the model (contract D4);
  - entries older than `history_retention_s` (12 h, D2) move to `<session_id>.archive.jsonl`.

## Using it from a client

The broker (`bin/gemma-server.start`) registers it as `PYRO:conversation@<broker>:<port>` next to `Gemma4Server`.

```python
import Pyro5.api

conv = Pyro5.api.Proxy("PYRO:conversation@zeus:3080")
sid = conv.open_session("default", "thinkpad-v6")["session_id"]      # same device -> same session (resumed)

conv.add_event(sid, "NOTICE", "SYSTEM", "system", "The front door opened.")
for ev in conv.submit_text(sid, "Hi, did anything happen?", "Andy"):   # TurnEvents, contract §3.5
    if ev["type"] == "sentence":
        tts.speak(ev["text"])                                          # stream to TTS / the face
    elif ev["type"] == "error":
        print(ev["code"], ev["message"])

conv.submit_video(sid, mjpeg_bytes, {"present": ["Andy"]})            # updates what the model knows
conv.interrupt(sid, turn_id, spoken_text)                              # barge-in: keep only what was said
conv.get_history(sid)                                                  # for the chat pane
```

Errors arrive as `RuntimeError("[Code] message")`: `[SessionNotFound]`, `[SessionClosed]`, `[SessionBusy]`,
`[TurnNotFound]`, `[ModalityUnsupported]`, `[InferenceFailed]`, `[InvalidArgument]`.

Personas:
- `"default"` uses the init config's `instruction_path`.
- Any other `persona_id` loads `configs/personas/<persona_id>.json`, `.txt` or `.md`.
- Per-session settings go in `open_session`'s `options`, which takes any `SessionConfig` field (`facts`,
  `assistant_name`, `max_new_tokens`, ...).
- Broker-wide defaults go in the init config under `"conversation": {...}`.

## Moving to PostgreSQL (later)

`schema.sql` holds the tables:
- `chat_sessions` maps to `SessionRecord`;
- `chat_history` maps to `TimelineEntry`, field for column;
- `chat_embeddings` holds pgvector `vector(768)` with an HNSW cosine index.

A `PostgresConversationStore` implements the 12 methods of `IConversationStore` (`store.py`); each method's
docstring names its SQL statement. Pass it to `create_service(store=...)`. Nothing else changes. The test suite runs
the same store tests against any implementation: add it to the `store` fixture in
`tests/conversation/test_store_and_model.py`.

## Memory search with embeddings (later)

`embeddings.py` is in place and off by default. To turn it on:
1. Start an embedding model behind an OpenAI-compatible endpoint, for example llama-server with `--embeddings` and
   EmbeddingGemma.
2. Set `embed_url` in the init config, or `$VOID_EMBED_URL`.

Then:
- committed entries are embedded on a background thread, so replies never wait for it;
- every turn recalls up to `recall_k` (4) relevant entries that have scrolled out of the recent window, into the
  last message as `[recalled from earlier in this conversation]`.

The vector index today is in memory (`InMemoryVectorIndex`). A `PgVectorIndex` over `chat_embeddings` (query in
`schema.sql`) replaces it, with the same three methods.

## Tests

- `tests/conversation/`: 39 offline tests with a fake gateway that records every prompt, plus a real in-process
  Pyro5 daemon. Run: `PYTHONPATH=custom_libs .venv/bin/python -m pytest tests/conversation -q`
- `bin/gemma4_server_harness.py --only conversation`: 9 live cases against a real llama-server.
  - 2026-11-28, E4B on the MacBook: the full harness passed 42 of 42.

## Not done yet

- **v6 client switch** (design items 8–10): move `process()`, the camera worker and file drops in
  `bin/v6_delores_ui.py` to `submit_text` / `submit_video` / `submit_document`, and delete the `chat` global and
  `persist_chat`.
- **Import tool** for the old `history_0.json` (item 11).
- **PostgreSQL store and pgvector index** (item 12).
- **HTTP/WebSocket gateway** for new frontends (contract §7).
- **PresenceTracker** as the perception filter that decides when to speak.
