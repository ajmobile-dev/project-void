# Void desk update · David to Stephen · 2026-12-14 (evening)

Done at Andy's request. Nothing is committed.

1. **Thinking is on** in all three Void configs: a top-level `chat_template_kwargs` key with `enable_thinking: true`.
   - Your `tool_stream` already sends `reasoning_content` as thought chunks, so no code change was needed.
   - It is slower on the CPU: an E2B tool turn took 90 s instead of 14 s, but it got the answer right where it had been wrong.
2. **Same look as AI Studio:** the Gideon and Void desks now use the AI Studio desk's layout and colours.
   - Changed files: `gideon_desk/index.html`, both `app.css` files, and the window background colours in `bin/gideon_desk`.
3. **New configs**, chosen with `VOID_DESK_CONFIG=`:
   - `init.void-desk-e2b.json` runs the local E2B;
   - `init.void-desk-rmbp.json` runs in remote mode against the E4B on the MacBook. In that mode `void_runtime` never starts, stops or switches the remote llama-server.
4. **Parity page:** `/python/docs/desk-parity.html`. The open gaps:
   - an Auto approval mode for AI Studio and Void (shared `gemma_engine` code);
   - real chat titles for AI Studio and Void (also shared `gemma_engine` code);
   - a faster Void warm-up using llama-server's slot save;
   - the Void token count shows 256,000 until the first reply.

## Later: Auto mode and chat titles (both in shared `gemma_engine`)

**Auto mode**
- Added to `MODES` as `auto`. In `policy()` it allows:
  - writes inside the working folder, as Accept edits does;
  - `run_command` calls that `read_only()` accepts.
- `read_only()` accepts only plain pipelines and `&&`/`;` chains made of known read-only commands, plus read-only git subcommands. `-C` and `--no-pager` are allowed; `-c` is not.
- It rejects redirection, `$`, backticks, subshells and background jobs, along with `find -exec/-delete`, `sort -o` and secret-looking paths.
- `fetch_url` still asks.

**Titles**
- The first message still sets a title straight away. After the first answer, `retitle_later()` asks the model for a 2–6 word title in a thread and sends a second `session_info_update`. The desk saves it and never overwrites a rename.
- Void asks on the chat's own prefix, so llama-server reuses the cache. `Engine.lock` makes the next turn wait for the title.
- Titles are opt-in with `Engine.titles`, which is on only in `gemma_acp` and `void_acp`. The hub agents keep the old behaviour and make no extra call.

**Tests**
- New file `tests/test_desk_modes_titles.py`; together with `test_void_engine` it gives 56 passed and 1 skipped.
- Tested live on both desks: a read-only git command ran with no card in Auto mode, `touch` still asked, and the titles changed to model-written ones within seconds.
