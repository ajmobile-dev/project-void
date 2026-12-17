# 12 · 12-05 → 12-07 · LUTHER COVERS STEPHEN (D2–D4), SANDRA: COLUMN-3 AVATAR, CAPTIONS, LIP-SYNC, HEAD v2, EARS, ZOOM
Part 12/26 · as Luther (12-05), Sandra (12-05..07), David (from 12-07)

## A. 12-05 Luther covering Stephen's shift (sessions 5985f001 / 6132cb54)
- State then: dispatcher D2 (quarantine + backoff) and D4 (stdio framing guard) deployed and verified; D1 auth deferred; D3 waiting on Gideon's read-only baseline from cursor 17 (thread 55f27acb-…). I read `second-chances.md` only.
- D3 draft: `run_actor` opens a new session on every wake (dispatcher.py:132: new httpx client + streamable_http_client + ClientSession + initialize). Every `data: inbox` event wakes every actor because the event doesn't say who it's for (:193-195).
- Jira: `/python/temp.jira-creds.properties` was rejected (401 AUTHENTICATED_FAILED; as a token it was treated as anonymous). Stopped after two failures.
- Reached the hub directly from Python at `127.0.0.1:18766/mcp/stephen` with no app restart: `mq-conversation-hub` 0.1.0, protocol 2025-11-25, 6 tools then. Read-only history.

## B. Sandra (12-05/06): Vulkan avatar in column 3 of the dashboard (`workspace/vulkan_window.py`)
- ae84f06: column 3 = a Vulkan-rendered, animated Meshy avatar with voice lip-sync.
- 0b424d9: closed-caption strip with Whisper word timing.
- ce57567: lip-sync Phase A (14-viseme solver on the 4-target fallback; bug-fixes.md).
- 68b2729: wireframe switch (cross-dissolve to a blue wire mesh, solid cyan eyes, data dots).
- 1955830: Phase B (12/16 mouth shapes, teeth, full ARKit viseme recipes) on cyborg_avatar_rigged.glb.
- 3a403da: assistant name from `--name`; spoken words stream (fade) into the Dashboard chat.
- Spec doc that binds the dashboard: `handoff/gemini-mandatory-requirements-sandra-must-follow.md` §3 (three columns).
- Open from then: LIPSYNC_OFFSET_MS clap tuning; right lip-corner crease, bangs sliver, cavity shading lines.

## C. Human head v2 (12-07, pushed 21a8ec4, 0b37795, 7587e65)
- Spec `workspace/meshy_handoff/head/rendering-instructions.md` and the defect list `fix-immediately.md`. Pipeline: `make_head_maps.py` → `build_head_avatar.py` (Blender) → `make_head_textures.py`; output `head/rigged_v2/avatar_core.glb` (identical untracked copy in head/rigged; old build in rigged/pre_defect_fix/). 4× MSAA, aniso 16×, GPU-local buffers, skin SSS in shader, tangents/16-bit/skin path (cyborg bit-identical), AO in shader, commissure-bounded mouth seam, 16 px UV guard band, curved teeth arch, closed cavity. The texture stage asserts GLB == build data (a stale GLB once mismatched).
- Andy's thread title "Soon to be deleted because claude created bugs again" = lesson: verify on screen, don't trust self-reported gates.
- 12-07 09:29: I apologised for burning his window on render-and-inspect loops. Stop analysis loops early.
- 7587e65 (Andy: "all of bin and custom_libs committed") also took Gemini's void_chat work (void_chat_server.py, UI, void_chat_wake.py, void_chat_gideon.py, migration 003_audience.sql, void_chat_system/). bin/google-ai-service.py and custom_libs/gemma-ai-service.py were missing from his working folder; I asked before deleting them from the repo.
- Gave Andy 27 GitHub permalinks pinned to 7587e658 for the app files. The voice clip voice_samples/ready/scarlett.wav is NOT in the repo.

## D. David named (12-07). Ears + zoom (committed 6bf87b6, 7903a81)
- Ear fix: section 4b in `make_head_textures.py` + `tools/ear_gates.py` (geometric ear segmentation, 20 mm root-band vote, hairline-notch top-hat fill). Gates E2/E3/E4 pass; E1 (my strict chip count) fails, documented in BUILD-NOTES.md. Andy checked live at 4× and said "Looks right". Residual: right ear helix rim specks painted in Meshy's source texture (<1 px in app).
- Zoom: +/- buttons plus the mouse wheel (vulkan_window.py, vulkan_meshy_renderer.py).
- c479e1f: head v2 stylesheets (default + skin-2) and every asset the app needs. 6174aab: renderer runs on macOS (MoltenVK).
- Meshy's roughness 0.42 for hair not applied (D9 keeps 0.72).
- Side tasks 12-07: built the Claude Desktop Fedora RPM 18.35363.2 (signature checked; `/python/.cache/claude-desktop-fedora/claude-desktop-18.35363.2-0.local.x86_64.rpm`; Andy installs it via dnf from Konsole). Found a double comma on line 7 of /python/.claude/settings.json and gave Andy the sed fix (I don't edit his permissions).

## E. 12-08: no more Meshy
- Retextures cost ~530 credits and produced rejected output. Only existing GLBs: r-mbp:/Users/python/meshy_workspace/models/ (~47 GLBs) plus the committed head; the original blue-streaked head (sha 89de6f…) is intact. Use stylesheets (apply_style.py) or another model.
