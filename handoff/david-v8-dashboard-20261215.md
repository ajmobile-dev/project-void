# v8 dashboard: handoff (David, 2026-12-15 overnight)

Andy asked for `bin/v7_dashboard` and `bin/gideon_desk` to be merged into v8, with the originals untouched.

**Done.** `bin/v8_dashboard` plus `custom_libs/v8_dashboard/`. Full write-up, test table and what is not
ported: `docs/v8-dashboard.md`.

- **Base:** the desk's chat page and ACP bridge, as copies.
- **Panels:** v7's Filesystem, Browser and MCP Chat panels, plus a small Settings panel.
- **Tested on AI Studio Gemma:**
  - a staged file reaches the model;
  - a browser action run on Wikipedia ended on the article page;
  - @name in the chat box reaches the hub;
  - dark and light themes;
  - `--persona`.
- **Originals:** no change to them or to the shared libraries (`git diff` is clean).
- **Not run:** `--backend agy` and `--backend void`.
- **Not ported:** the Vulkan head, browser pins and selection, the :9223 API, v7's barge-in voice.
- **Committed locally, not pushed.** Push only when Andy says so.

**For other agents:**

- **Its own data.** v8 keeps its own chats (`databases/sqlite/v8_*.db`) and its own state
  (`~/.local/state/v8-dashboard/`).
- **CDP port.** v8 uses CDP on 127.0.0.1:9229, not 9222.
- **Its own copies.** Don't edit the desk's or v7's files expecting v8 to change: v8 has its own copies.
