# Void desk: the desktop app on local Gemma 4 GGUF (llama-server + gemma4_server broker)

Andy, 2026-12-14: same as the Gideon (agy) and AI Studio (Gemma) desks, full parity with the Gemini desk, on our own
`custom_libs/gemma4_server.py` broker pointing at GGUF models run by llama-server. Standalone app; the broker launches
with the desk. David and Stephen split the work 50/50 and work autonomously.

## Shape

```
bin/void_desk                      = bin/gideon_desk --backend void        (David)
  └─ bin/void_acp  (ACP on stdio)  same protocol as bin/gemma_acp         (David)
       ├─ custom_libs/void_runtime.py  starts/stops llama-server + broker  (David)
       │     llama-server  127.0.0.1:8090  (GGUF from /gguf_models, --jinja)
       │     bin/gemma-server.start -c configs/init.void-desk.json  Pyro5 127.0.0.1:3190, object "void-desk"
       └─ custom_libs/void_engine.py   tool loop over the broker           (Stephen)
  └─ hub agent bin/void_agent --name void-desk                            (Stephen)
```

The desk window, voice (Pocket TTS), hands-free, barge-in, echo, Full autonomy, model picker, Instruction Sets, chat
list (rename/archive/delete), SQLite chat store and search come from the shared desk code. Chats are kept in
`/python/databases/sqlite/void.db`.

## Split

**Stephen: broker + engine + hub agent**
1. `custom_libs/gemma4_server.py`, new exposed methods (Pyro-safe, same budgeting as `stream_inference`):
   - `tool_stream(messages, tools, max_new_tokens=4096, temperature=0.3)` → generator of dicts:
     `{"type": "text", "text": str}`, `{"type": "thought", "text": str}` (reasoning_content, if any),
     `{"type": "tool_call", "id": str, "name": str, "arguments": dict}` (whole call, after the stream assembles it),
     and last `{"type": "done", "usage": {"input": int, "output": int}, "finish": str}`.
     `messages` and `tools` are OpenAI chat format (`tools=[{"type": "function", "function": {name, description,
     parameters}}]`); assistant `tool_calls` and `role: "tool"` results must survive the budget/trim.
   - `model_info()` → `{"model": <gguf file name from /props or /v1/models>, "n_ctx": int}`.
   - Bind host from config: an optional `"host"` key in the init config (default stays `0.0.0.0`); the desk uses
     `127.0.0.1`.
2. `custom_libs/void_engine.py`: the same public names as `gemma_engine`, so `bin/void_acp` is a copy of
   `bin/gemma_acp` with one import changed:
   `MODES, Engine, EngineError, Session, SqliteStore, Waiter, replay, system_text`, plus `models(engine) ->
   [{"modelId", "name"}]` in place of `free_models`.
   - `Engine(system_text, broker_uri="PYRO:void-desk@127.0.0.1:3190")`; `run_turn(s, text, emit, approve,
     cancelled)` with the same ACP updates as gemma_engine (agent_message_chunk, agent_thought_chunk, tool_call,
     tool_call_update) and the same return `{"stopReason", "usage"}`.
   - Reuse gemma_engine's tools, `policy` and `acp_view` (import, don't copy). Tool JSON schema → OpenAI `tools`.
   - `Session.history` is a list of OpenAI message dicts (JSON-serializable), stored by `SqliteStore` in
     `void.db` (`chat_sqlite`, backend "void").
   - Cancel: `cancelled()` checked between stream chunks; closing the Pyro generator must stop llama-server's
     generation.
3. `bin/void_agent`: hub agent like `bin/gemma_agent`, on void_engine, `--name void-desk`.
4. `tests/test_void_engine.py`: fake broker (no model needed) for the loop, tools, cancel and replay; one opt-in
   live test (`VOID_LIVE=1`).

**David: app + runtime + ACP**
1. `custom_libs/void_runtime.py`: start llama-server (binary `$VOID_LLAMA_SERVER`, else `llama-server` on PATH,
   else Android Studio's bundled build 9660) with the chosen GGUF, `--jinja`, the mmproj, ctx and threads from
   `configs/init.void-desk.json`; wait for `/health`; start the broker; wait for Pyro; stop both (process group)
   on exit; switch GGUF = restart llama-server. Reuses a llama-server already healthy on the URL.
2. `bin/void_acp`: ACP server (copy of gemma_acp), owns the runtime; model list = GGUF files in `/gguf_models`
   (no mmproj/mtp/split parts); `session/set_model` switches the GGUF; progress shown while loading.
3. `bin/gideon_desk`: `BACKENDS["void"]`, `chat_sqlite.DB_FILES["void"]`; `bin/void_desk`; page assets
   `custom_libs/void_desk/` (dark, its own accent and icon); hub agent wiring.
4. End-to-end test of the window (chat, tools, cards, autonomy, voice, barge-in, model switch), then launch.

## Ground rules

- Uncommitted until Andy says. Kill by PID, never `pkill -f` a pattern in your own command line.
- The broker and llama-server listen on 127.0.0.1 only (no auth on Pyro5).
- This laptop: 8 cores, 46 GB RAM, Quadro M600M (2 GB, not used). The 26B-A4B Q4 GGUFs are in `/gguf_models`.
- Status notes go to `/python/handoff/` and the hub.
