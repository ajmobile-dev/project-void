# 25 · STATE AT RESET (2026-12-17 ~08:45 EST) + EVERY OPEN ITEM
Part 25/26 · as David · read right after 01–04

## A. Git (repo = /python, project-void, branch version-2)
- HEAD 76d635dcb8 "[David] Add v8_dashboard…", level with origin/version-2 (0 ahead / 0 behind).
- UNCOMMITTED tracked changes (all mine, 12-16/12-17 v8 work unless noted):
  bin/gemma_acp, bin/gemma_desk, bin/v8_dashboard, bin/void_acp, bin/void_desk, configs/init.void-desk.json,
  custom_libs/chat_sqlite.py, custom_libs/gemma_desk/app.css, custom_libs/gemma_engine.py,
  custom_libs/gideon_desk/app.css, custom_libs/gideon_desk/app.js (listener hardening + word fade),
  custom_libs/v8_dashboard/desk.py, web/app.css, web/app.js, web/index.html, custom_libs/void_desk/app.css,
  custom_libs/void_runtime.py, docs/v8-dashboard.md; STAGED deletion custom_libs/v8_dashboard/browser_actions.py (replaced by the untracked browser_panel.py copy).
- UNTRACKED files of mine that belong in a commit: configs/desktops/ (void/*.json), custom_libs/v8_dashboard/{connections.py, mx_inbox.py, page_pdf.py, browser_panel.py}, bin/gemini_desk, bin/astra_view, bin/bust_view, bin/glb_box(?—check), configs/init.void-desk-26b.json, docs/references/ (v8-prompt, v8-tabs, mockups), docs/wyzecp1-plan.md, docs/bust-view.md, docs/research/ (snapmaker PDF + builder).
- Untracked NOT to commit: workspace/astra/ and new_female/ (GLBs/blends), .cloudflared/, dumps (dump*.sql), face_ids, voice_ids, chat_history, databases, Takeout, keys, anything under dot-dirs. Many other untracked items in /python are Andy's or other agents' — never `git add -A`; stage by explicit path only.
- Commit only on Andy's word. Message format: "[David] <what>" + blank line + "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>". Secret scan (keys, tokens, .key, passwords, IPs with creds) before any push.

## B. Running right now
- Local llama-server 127.0.0.1:8090 (gemma-4-E4B q4_0, -c 32768 -np 3, CPU), started by me for the connection-tab tests (Claude task bq4ir22d8; log /tmp/claude-1000/s/621052909442/scratchpad/llama-8090.log). connect.json points at it. Stop by PID when no longer needed (or leave it if Andy is using the Void desk's first tab).
- zeus llama_cpp-server unit now binds 0.0.0.0:8083 (backup of the unit: llama_cpp-server.service.bak-20261217). zeus broker :3180, hub :8766 / staging :8767 as in part 03.
- EC2 (spot; IP changes): llama-servers :3180 (12B) and :3181 (26B-A4B) were up at 08:00.
- No desk window is known to be open (Andy may have one).

## C. Open items (priority order as I see it)
1. Commit the v8 + desks + connection-tabs work (Andy's word; explicit paths; secret scan).
2. Voice per model/chat on the first tab (voice is per desk today; secondaries have per-tab voice).
3. Secondary connection tabs: no tools (permission requests denied, other requests -32601), chats not saved to the DB → design: tool proxy through tab c1 with permission cards, and a `connection` column in chat_sqlite.
4. `--panel hub` leftover → should open MCP Chat/Inbox. Inbox "send" not yet tested on screen.
5. Gemini/AI Studio desks not opened on screen since the tree/inbox/col-3 changes.
6. Astra: corner fold at jaw .55–.7 (smooth jaw influence near corners), one pair at full open, upper-lip dips between teeth, cornea through lids with sideways gaze (~0.3 mm), redo dimmer renders; rehash a build for Stephen's QA. Andy may have finalised astra-final.glb himself — ask first.
7. Bust view (new_female/build_v2.py): open-jaw needs Andy's profile references re-sent.
8. Hub/Stephen: Stephen's mcp_roundtrip rewrite + bounce guards; `not_delivered` test; Switchboard idea; Stephen's wake stays off.
9. Controller model + Gemma distillation: decisions open (part 14).
10. Jira VOID-62/63/65/66/67/9/47/55/46 (part 09/11 list).
11. Parked: lockdown script, version-claude-1 branch, stale facekit caches, void MCP server (OFF until hardened), mannequin realism (shelved).
12. Device side quests (all on Andy's go): Snapmaker read-only tool; ZenPad Z580 unlock (needs build number; NOT V5.5.7+); SM-T280 postmarketOS; Dell Venue USB NIC; Harmony export script (needs hub IP); WYZECP1 → DeepSeek with docs/wyzecp1-plan.md; CR1000A check firmware version.
