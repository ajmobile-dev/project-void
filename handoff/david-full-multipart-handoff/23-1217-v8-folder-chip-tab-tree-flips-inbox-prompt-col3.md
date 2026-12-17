# 23 · 12-17 (04:45 → 06:50) · v8: FOLDER CHIP (set_cwd), TAB TREE, CARD FLIPS, EMAIL INBOX, PROMPT IN COLUMN 3, connect.json
Part 23/26 · as David · NOTHING committed

## A. Folder chip = working-folder picker (Andy: "the 'python' [chip]... a button that opens an explorer to select a directory... the model's cwd changes"; "It works")
- QFileDialog folder picker; the cwd changes live in the open chat:
  - gemma_acp / void_acp: new ACP method `_v8/set_cwd` (works mid-reply; next tool step uses it);
  - agy: reads its folder only at start → desk restarts agy in the new folder + `session/load` (after the current reply);
  - an empty new chat just starts fresh there.
- The chip + tooltip update; the next message tells the model; chat moves (`ChatDB.set_cwd`); history grouped by folder. Files: desk.py, bin/v8_dashboard, web/index.html, web/app.js, bin/gemma_acp, bin/void_acp, custom_libs/chat_sqlite.py. Old gideon_desk unchanged (back ends just gained one extra call).
- Note: app.js had other on-disk changes I hadn't seen; my edits went in cleanly.

## B. Two test messages to Stephen on the hub (accepted; no reply required; his wake is off).

## C. Tab tree, flips, inbox (Andy queued instructions, then "start"; reference `docs/references/v8-tabs/tab-layout-20261217.png` and later mockups)
- Left column: **Dashboard** (tree) → **Chats** (+ New chat, HISTORY, Search chats, chat list with ⋮) and **MCP Chat/Inbox** (Show/hide inboxes checkbox); then Instruction Sets, Filesystem, Browser (kept: it's in his second mockup), Settings. The separate MCP Chat tab is removed; the old chat sidebar folded into the tree.
- Clicking Dashboard: children slide down + fade in; any other tab folds them away, closes the inbox and unchecks Show/hide.
- **Card flips** (Andy: "android flip view... every subchild that requires its own view is a flip view"): I listed ViewFlipper / Flipboard FlipView / 3D card flip / card stack; he didn't pick → I built the recommended card flip (rotate on the middle axis ~0.4 s; down the list flips one way, up the other) for chat↔chat and Chats↔Inbox.
- **Inbox split** (Andy: "slide up from the bottom of the chat window view instead, so it becomes a split vertical view"): chat on top, inbox below, draggable divider, 50/50 start; column 3 stays blank.
- **Email-style inbox** (Andy's mockup `docs/references/...`, "my apologies... this is the new view"; "Looks right"): new `custom_libs/v8_dashboard/mx_inbox.py`. Header: Compose, "MCP Message Exchange" + status dot (green live / blue history / red offline), "Live · N messages", Clear view (hides only), Newer/Older paging. Rows: checkbox, star (saved), coloured avatar, "David (david → stephen)", preview + "Delivered #N", time. Divider. Reading pane: first line as subject, Reply, ⋯ (copy), close, ↗ (full height), sender/route/time/delivery #, raw content as formatted JSON. Compose/Reply/Forward form (From = this dashboard's hub name; To = anyone connected; Ctrl+Enter). Reply links via parent_id (thread); Forward quotes. Refresh newest page every 5 s while showing. Reads `mq_hub.message` via psql (PGHOST zeus, PGUSER void, PGDATABASE mx_chat); sends via `local_mcp_client.shared_call("dashboard", URL, {"X-MX-Participant": sender}, "send", {recipient, payload, idempotency_key, parent_id, conversation_id})`. Old Qt hub panel untouched (no longer used here). Tested reading (50 messages, newest #280); sending not tested on screen.
- **Prompt box moved to the foot of column 3** (Andy: "FROM THE DASHBOARD CHAT, MOVE THE USER INPUT AREA INTO THE LAST COLUMN"): the page spans the window; `--stage-w` from `_size_columns`; rest of col 3 blank for the head. Rule updated (part 02).
- The input follows the highlighted chat: model, thinking, approval mode AND its working folder (opening a chat takes its cwd; agy restarts there). History shows chats from every folder.
- Not done: **voice per model** (voice is one setting per desk).
- Sync (Andy: "synchronize the other desktops"; "as long as the features exist in all three, then we're good"): all three launchers run the same v8 code; tested only in the Void desk. gideon_desk and v7 are originals → untouched.

## D. v8 CLI (Andy: "how many parameters does it require?") — none; 13 optional
- `--backend agy|gemma|void` (default agy), `--name`, `--user`, `--no-hub`, `--persona FILE` (repeat), `--share-v7-browser`, `--ai-studio-key`, `--prompt TEXT`, `--share PATH` (repeat), `--panel files|browser|hub|settings` (**hub is now a leftover**), `--mark URL`, `--screenshot FILE`, `--screenshot-delay SECONDS` (default 8). Use `--screenshot` to self-check layouts.
- Andy: "I only want this feature for the void desktop... create /python/configs/desktops/void/connect.json with those parameters prefilled" → done (13 keys; ai_studio_key empty: a key shouldn't sit in a config; `_about` said the desk didn't read it yet). Then the connection-tabs work (part 24).
