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

One Qt Widgets window (v7 is Widgets; the desk is QML), opened maximized as v7 is. **Three columns, as in v7:**

| Column | What it holds |
| --- | --- |
| 1, left (298 px) | The tabs: Dashboard, Instruction Sets, Filesystem, Browser, MCP Chat, Settings |
| 2, middle (to half the window) | The view of the chosen tab, and nothing else |
| 3, right half | The rendering column. Only the head goes here; until the head is ported it stays blank |

**Nothing but the head goes in column 3.** The first build opened the panels there, beside the chat; that was
wrong and was changed on 12-15 at Andy's word.

- **Dashboard** is the desk's chat page: a copy in `custom_libs/v8_dashboard/web`, wired to the desk's bridge
  over QWebChannel. Everything in the desk works as it does there:
  - saved chats, search, rename, archive;
  - tool cards and approval modes, Full autonomy;
  - model picker, voice and microphone.
  - The chat history list starts folded to its icons, since the middle column is narrow; the menu button opens it.
- **Instruction Sets** and **Settings** are page views in the desk's style.
- **Filesystem, Browser and MCP Chat** are v7's Qt panels. The page shows a view with the tab's title and a
  frame (`#panelSlot`) and tells the window where the frame is (`bridge.panel_rect`); the window lays the panel
  over it. While one is open, the chat is not on screen (as in v7: one tab's view at a time). A marked browser
  page goes with your messages whichever tab is open.
- **Run settings** (the model picker, approvals, Full autonomy, tools, voice) opens over the chat when you press
  **Select model**, inside the middle column. Press it again to close it. (The desk hid this panel on pages under
  1400 px, so for a while v8 had no model picker; fixed 12-15.)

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

### Browser (v8's copy of v7's panel: no page reading; the PDF mark)

Changed at Andy's word on 12-15 (13:00): everything that read pages for the model is gone, and pages reach the
model only when you mark them.

- **The PDF check mark** sits beside DevTools on the browser's top bar. Checking it marks the tab you are on;
  each tab keeps its own mark, and the check mark follows the tab you switch to.
- **What the model sees.** Only marked pages. While a tab is marked, each message you send carries that page as
  it is at that moment: v8 prints it to PDF (Chromium's own print, no script in the page), reads the PDF's text
  and puts it in the hidden context block, wrapped as untrusted web content with the page's title and address
  (no query string). Unmarked pages and a closed Browser tab tell the model nothing.
- **Size.** At most 30,000 characters per page (`V8_PAGE_MAX`); more is cut, and the cut is marked.
- **Images.** None of the back ends takes images or files, so the PDF goes as its text. A page that is all
  images gives "(the PDF has no text)".
- **AI Studio free tier.** 16,000 input tokens per minute per model; a marked page is up to ~7,500 tokens and goes
  with every message, so two messages inside a minute can hit 429. Unmark the page once you have what you need.
- **Taken out:** the browser action protocol (the model proposing clicks and typing, the Approve cards, the
  dash's own turns and their retries), page maps over CDP, and v7's page script (pins, "Ask about this" in the
  right-click menu, selection notes). `custom_libs/v8_dashboard/browser_panel.py` is v8's copy of
  `custom_libs/browser_panel.py` without them; the shared file is unchanged. v8's `browser_actions.py` was
  deleted at Andy's word (12-15); it is in git history at 76d635dcb8.
- **No remote debugging by default.** Nothing outside the window can read its pages. `V8_CDP_PORT=<port>` turns
  CDP on, on loopback only, for testing.
- **Own profile.** `~/.local/state/v8-dashboard/browser`, so v7's sign-ins are not shared unless you pass
  `--share-v7-browser`.
- **`--mark URL`** opens URL in the Browser tab and marks it at start.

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
| `custom_libs/v8_dashboard/desk.py` | copy of `bin/gideon_desk` minus the QML window, plus v8 hooks (context block gathered before each send, @name routing, turn-end signal, panel slot) |
| `custom_libs/v8_dashboard/web/` | copy of the desk page (`app.js`, `markdown.js`, `icon.svg` from gideon_desk; `app.css`, `index.html` from gemma_desk) with the dash tabs, the panel and Settings views, hub notices, dark theme and shorter 429 notices added |
| `custom_libs/v8_dashboard/files_panel.py` | copy of v7's `FilesystemPanel`, `DropStagingTree`, `ThumbnailIconProvider` and file readers |
| `custom_libs/v8_dashboard/browser_panel.py` | copy of v7's `BrowserPanel` without the page-reading hooks, with the PDF mark |
| `custom_libs/v8_dashboard/page_pdf.py` | new: marked pages printed to PDF, as text for the context block |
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
- 12-15 13:00: Andy: "nothing appears in the third column except for the head, or else it remains blank". The
  panels moved into the middle column as tab views (desk-styled title and frame); Settings became a page view;
  the right half is a blank rendering column; the window opens maximized; the chat history starts folded and the
  composer's controls wrap. Checked by screenshot: Dashboard, Filesystem (light and dark), Browser, MCP Chat,
  Settings, and switching from Filesystem back to Dashboard.
- 12-15 13:06–14:20: the Browser tab's page reading for the model is taken out (action protocol, page maps, v7's
  page script, CDP by default). The PDF check mark beside DevTools marks a tab; marked pages go with each
  message as PDF text. Tested on Gemma 4 26B: with the Brown pelican article marked, it named the page and
  summed it up from the PDF text (30,439-character prompt). Run settings (the model picker) was hidden on
  v8's narrow page; it now opens over the chat in the middle column.
