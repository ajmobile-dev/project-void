# v8 dashboard

`bin/v8_dashboard` merges `bin/v7_dashboard` and `bin/gideon_desk` into one app.

- **Asked:** Andy, 2026-12-15, with the originals kept untouched.
- **Built:** by David overnight on Andy's authority, and tested against AI Studio Gemma (free tier).
- **Originals:** v8 is built only from new files and copies. `git diff` shows no change to:
  - `bin/v7_dashboard`, `bin/gideon_desk`, `custom_libs/gideon_desk|gemma_desk|void_desk`;
  - the shared libraries it imports: `browser_panel.py`, `browser_axtree.py`, `mcp_chat_panel.py`,
    `mcp_chat_manager.py`, `agy_acp.py`, `chat_sqlite.py`, `desk_voice.py`, `local_mcp_client.py`,
    `gemma_engine.py`, `bin/gemma_acp`, `bin/void_acp`.

## Run it

```bash
bin/v8_dashboard --backend gemma
```

| Flag | What it does |
|---|---|
| `--backend agy\|gemma\|void` | Gemini through agy (default), AI Studio Gemma, or the local GGUFs, as in the desk |
| `--no-hub` | don't start the back end's hub agent (the desk's child agent); the MCP Chat tab works either way |
| `--persona FILE` | put a persona or instruction file on Instruction Sets, enabled (repeatable). This is v7's `--instructions` |
| `--share PATH` | stage a file or folder on the Filesystem tab at start (repeatable) |
| `--panel files\|browser\|hub\|settings` | open a dash tab at start |
| `--share-v7-browser` | use v7's browser profile (its sign-ins) instead of v8's own |
| `--user`, `--name`, `--ai-studio-key`, `--prompt`, `--screenshot` | as in the desk |

`GEMMA_DESK_MODEL=gemma-4-26b-a4b-it` preselects a model, as in the desk.

## What it is

One Qt Widgets window (v7 is Widgets; the desk is QML).

- **Left: the desk's chat page.** A copy of it, in `custom_libs/v8_dashboard/web`, wired to the desk's bridge
  over QWebChannel. Everything in the desk works as it does there:
  - saved chats, search, rename, archive;
  - tool cards and approval modes, Full autonomy;
  - model picker, voice and microphone, Instruction Sets.
- **The page's left tab column** gains Filesystem, Browser, MCP Chat and Settings.
  - Clicking one opens that panel on the right, beside the chat.
  - Clicking it again closes the panel.
  - The chat stays visible, so you can watch the Browser tab and the chat at once.

### Filesystem (v7's panel, copied)

- **How files reach the model.** Staged files and folders go with your next message, in a hidden block. Each
  file goes once per chat.
  - Folders are expanded as v7 does it: at most 100 files, with hidden and tool folders left out.
  - PDFs and .docx files are read as text.
  - Images are named, not sent: none of the ACP back ends takes images.
- **Why not the Context Bank.** v7 sent files to the Void broker's Context Bank. The desk's back ends have no
  Context Bank, so v8 sends the text in the prompt instead.
- **Size limits.** At most 60k characters per file and 120k per message (`V8_SHARE_FILE_MAX`,
  `V8_SHARE_TURN_MAX`). Files over the message budget go with the next message.
- **Taking a file out of staging** tells the model to stop using it.
- **In the chat**, your message shows "Shared files / browser page attached" above it. The block itself is
  hidden.

### Browser (v7's panel, imported as is)

v7's action protocol is ported onto the desk's bridge (`custom_libs/v8_dashboard/browser_actions.py`).

- **What the model sees.** While the Browser tab is open, each message carries the current page's title and
  address, plus the action rules. With the tab closed, the model is not told about the browser.
- **How a step runs:**
  1. The model ends a reply with one `[[browser-action]] {...} [[/browser-action]]` block. The block is held
     back from the chat and from the voice.
  2. The dash reads the page with `page_map`.
  3. The chat shows a card: **Approve** or **Cancel**. In Full autonomy the step runs at once, and the card
     records what was done.
  4. The dash sends the result back as its own turn, shown as "↻ …".
- **Rules copied from v7:**
  - one action per reply;
  - refs only from the latest map;
  - password, card and one-time-code fields are refused;
  - at most 8 automatic steps per message of yours (30 in Full autonomy).
- **Own profile and port.** v8 has its own browser profile, `~/.local/state/v8-dashboard/browser`, so v7's
  sign-ins are not shared unless you pass `--share-v7-browser`. Page maps use CDP on `127.0.0.1:9229`
  (loopback only), so v7 can keep 9222 at the same time.
- **AI Studio rate limit.**
  - The free tier allows 16,000 input tokens per minute per model, and each browser step resends the whole
    chat with its page maps. Two steps inside a minute usually hit 429.
  - When the dash's own step hits it, v8 waits at least 60 s and asks again, up to twice in a row.
  - The 429 is shown as one line, not the whole JSON.

### MCP Chat (v7's panel, imported as is)

- **@name.** Typing `@name text` in the chat box sends the text to that hub member instead of the model. The
  chat shows "Sent to @name on the hub."
- **Unknown names.** A name that is not on the hub goes to the model as normal text.
- **Hub roster unavailable** (hub down, or the name is taken): an @name message is not sent anywhere, and the
  chat says why.
- **Replies** show up in the MCP Chat tab, as in v7. The panel's "@" button pre-fills the chat box, and its
  Dashboard button closes the panel.
- **Your hub name** comes from `~/.config/mx-chat/participant` (or `MX_CHAT_PARTICIPANT`), as in v7.

### Settings (new, small)

- Light or dark theme, for the page and all the panels.
- Window opacity.
- Where v8 keeps its data.
- v7's panel colour picker is not ported.

### Data (separate from the originals)

| What | Where |
|---|---|
| Chats | `databases/sqlite/v8_<backend>.db` (the desk keeps `gemini.db`, `ai_studio.db`, `void.db`) |
| Settings, instruction sets, voice, autonomy, browser profile, hub agent log | `~/.local/state/v8-dashboard/` |

## Files

| File | From |
|---|---|
| `bin/v8_dashboard` | new: the window, panels, @name routing, settings |
| `custom_libs/v8_dashboard/desk.py` | copy of `bin/gideon_desk` minus the QML window, plus v8 hooks (context block, action holdback, turn-end signal, dash turns, action card and panel slots) |
| `custom_libs/v8_dashboard/web/` | copy of the desk page (`app.js`, `markdown.js`, `icon.svg` from gideon_desk; `app.css`, `index.html` from gemma_desk) with the dash tabs, action cards, hub notices, dark theme and shorter 429 notices added |
| `custom_libs/v8_dashboard/files_panel.py` | copy of v7's `FilesystemPanel`, `DropStagingTree`, `ThumbnailIconProvider` and file readers |
| `custom_libs/v8_dashboard/browser_actions.py` | v7's action protocol helpers (copied), with v7's dash-side flow moved onto the bridge |
| `custom_libs/v8_dashboard/share.py` | new: staged files to prompt text |

## Not ported (yet)

- **The Vulkan head (v7 column 3).** Left out on purpose for this pass. It would come in as a third column,
  behind a flag.
- **The Void broker chat (`BrokerChat`, Pyro).** Its job is done by the desk's back ends. `--backend void` runs
  the same local GGUFs through `void_acp`. Persona temperature and other broker-only fields have no ACP
  equivalent.
- **Browser pins, pointing and selection attachments.** The Browser panel still shows pins, but v8 sends only
  the page reference and page maps. v7 also attached pinned elements and the selection.
- **v7's browser control API on :9223** (`BrowserControlServer`).
- **v7's barge-in voice and Whisper tiny.en.** v8 uses the desk's voice (Pocket TTS played in the page,
  Chromium echo cancelling, Whisper small.en).
- **v7's overlay look:** frameless window, translucent columns, tab pills, separator animation.

## Tests (2026-12-15, AI Studio Gemma, `--no-hub`)

| Test | Result |
|---|---|
| Start-up, page, bridge, model list | ok (screenshot) |
| Staged file reaches the model (`--share note.txt`, "what is the code word?") | ok: "PELICAN-42", on 26B A4B and 31B |
| Browser actions on Wikipedia ("search for Brown pelican and open the article") | ok: map, click, type, a failed type reported back (not_editable), suggestion click. The tab ended on en.wikipedia.org/wiki/Brown_pelican. The run hit the 8-step cap and three 429s; the retries carried it on. |
| @david from the chat box | ok: delivered on the hub (checked in David's inbox) |
| Hub roster unavailable (name taken) | first try went to the model silently; fixed, it now says why and sends nothing |
| Dark theme with MCP Chat open, light theme with Filesystem open | ok (screenshots). Dark is a first pass: main colours only |
| `--persona` on Instruction Sets | ok |
| Chat title when files are attached | was "⟦dash-context⟧ Files…"; fixed (the block now goes after your text) |
| `--backend agy` and `--backend void` | not run. agy uses Andy's Gemini quota; void would start a second llama-server next to the E4B desk that was running |

The test chats are in `databases/sqlite/v8_gemma.db`. Delete them from the chat list if you don't want them.

## Progress log

- 12-15 04:16: package created from copies; Filesystem panel copied (imports made explicit; it loads).
- 04:24: first start on gemma; the window, page and bridge work.
- 04:30: staged-file test passed.
- 04:35–05:05: browser action tests; the rate-limit retry added, and later made to wait at least 60 s.
- 05:10: @name to the hub works; a roster problem is now reported; dark-theme fixes; titles fixed.
