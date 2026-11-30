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
- **Oversized input is condensed** (`condense.py`), map-reduce style, when a message is bigger than half the context
  or a persona bigger than 35% of it:
  - the first and last paragraphs of a message stay word for word (the request is usually there);
  - a rewrite is accepted only if every number, quoted string, link and code-like name survives; otherwise the piece
    is split, retried, and finally kept as written;
  - the timeline keeps the original, and a condensed persona is cached so the cache prefix stays stable.
  - Measured on E4B, 2026-11-29: 30 distinct rules, 3,061 tokens to 800-940, 30 of 30 rules kept and the right answer
    in 5 of 5 runs, about 22 s. With 24 rules that contain no numbers: 23 of 24 kept. **It can still lose a rule that
    has no number or name to check.** The first version (41d1382) kept 19 of 30 and lost the question.
  - Condensing belongs to its turn (2026-11-30): `turn_started` arrives first, and `interrupt`, `close_session` or a client that
    closes its connection stops it, also in the middle of a rewrite. The timeline keeps the whole message; the prompt gets a
    short cut of it. A client that vanishes without closing (a dead network) is not noticed until TCP gives up. A camera
    call that has to condense the persona is not covered.
- **Camera:** every clip is described and stored, but only the newest 3 descriptions per camera go into the prompt, and
  frames take at most half the context. `Gemma4Server` budgets 1,024 tokens per image, so 8 frames on an 8,192 context
  would drop the whole history and leave 16 tokens for the answer.
- **Persona and traits:** the persona JSON is the source of truth. `set_traits` changes the values inside the persona (one
  set of numbers) and records what moved; `set_instructions` replaces the persona. `open_session` options also apply
  when a session is resumed.
- **Crash-safe and restart-safe:**
  - an append-only, fsynced JSONL log per session in `/python/data/conversations/` (`$VOID_DATA_DIR`, or
    `conversation_dir` in the init config);
  - a reply that was being generated when the broker died comes back `FAILED`, and `FAILED` replies are never
    shown to the model (contract D4);
  - entries older than `history_retention_s` (12 h, D2) move to `<session_id>.archive.jsonl`.

## Using it from a client

The broker (`bin/gemma-server.start`) registers it as `PYRO:conversation@<broker>:<port>` next to `Gemma4Server`.
Use `client.py`, as `bin/v6_delores_ui.py` does. It works with Pyro5's serpent and marshal serializers (v6 uses marshal).

```python
from conversation.client import ConversationClient, conversation_uri

conv = ConversationClient(conversation_uri("PYRO:void@zeus:3080"), client_id="thinkpad-v6",
                          persona=lambda: json.load(open(persona_path)),     # read before every turn
                          options={"assistant_name": "alba", "user_name": "Andy"})
for sentence in conv.sentences("Hi, did anything happen?", "Andy"):           # close it early = barge-in
    tts.speak(sentence)
conv.video(mjpeg_bytes, present=["Andy"])
conv.document("report.pdf", text, "Andy", {"summarize": True})
conv.event("The front door opened.")
conv.history()                                                                # for the chat pane
```

Errors arrive as `RuntimeError("[Code] message")`: `[SessionNotFound]`, `[SessionClosed]`, `[SessionBusy]`,
`[TurnNotFound]`, `[ModalityUnsupported]`, `[InferenceFailed]`, `[InvalidArgument]`.

Personas:
- `"default"` uses the init config's `instruction_path`.
- Any other `persona_id` loads `configs/personas/<persona_id>.json`, `.txt` or `.md`.
- Per-session settings go in `open_session`'s `options`, which takes any `SessionConfig` field (`facts`,
  `assistant_name`, `max_new_tokens`, ...).
- Broker-wide defaults go in the init config under `"conversation": {...}`.

## Two models (`gemma4_DualServer.py`)

`bin/gemma-dual-server.start` runs `custom_libs/gemma4_DualServer.py`: a text model (the brain, e.g. 26B without its
projector) and a media model (the senses, e.g. 12B with its mmproj), each on its own llama-server. The models only
exchange text. `Gemma4DualServer` subclasses `Gemma4Server`, so the Pyro5 interface is identical; `gemma4_server.py`
and `bin/gemma-server.start` are unchanged. Config: `configs/init.gemma-4-26b-12b-dual.json`.

- `DualGateway` sends camera and image requests straight to the senses model, without persona or conversation, and keeps
  face ID's names (`[scene] present: ...`). Spoken audio is written down first, so the timeline holds the words.
- `"spoken_input": "transcribe"` (default): the senses model writes down what was said and the brain answers.
  `"direct"`: the senses model answers `audio_input_inference` itself.
- If the media server is down, text keeps working, and the media server is reconnected on the next media call.
- 2026-11-30, EC2 g6e.xlarge (L40S): harness 40 of 42 twice (the two misses expect an 8k context), live check all passed
  twice. `--media-url` runs `bin/gemma4_server_harness.py` and `bin/conversation_live_check.py` against a pair.
- Tests: `tests/dual/` (14, with two fake llama-servers).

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

- `tests/conversation/`: 86 offline tests: a fake gateway that records every prompt, real in-process Pyro5 daemons
  (serpent and marshal), and `bin/v6_delores_ui.py` itself headless (offscreen Qt, hardware modules stubbed).
  Run: `PYTHONPATH=custom_libs .venv/bin/python -m pytest tests/conversation -q`
- `bin/gemma4_server_harness.py --only conversation`: 9 live cases. 2026-11-29, E4B on the MacBook: full harness 42 of 42.
  Its condense case repeats one sentence, so it proves little; use the next one.
- `bin/conversation_live_check.py --llama-url http://host:port`: what v6 does, live: memory, a trait edit in the file,
  changing camera scenes, a broker restart, erase, and the 30-rule condense check.

## Not done yet

- **v6 on real hardware** (microphone, webcam, TTS, face host): only tested headless so far.
- **Import tool** for the old `history_0.json` (item 11).
- **PostgreSQL store and pgvector index** (item 12).
- **HTTP/WebSocket gateway** for new frontends (contract §7).
- **PresenceTracker** as the perception filter that decides when to speak.
