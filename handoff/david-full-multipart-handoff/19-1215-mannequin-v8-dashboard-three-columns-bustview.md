# 19 · 12-15 · REPO SYNC, MANNEQUIN, v7 vs DESK COMPARISON, v8 DASHBOARD, THREE COLUMNS, BROWSER PDF, BUST_VIEW (new_female)
Part 19/26 · as David (+ "my fork")

## A. Repo sync (Andy: "sync up the repo"; "I own those")
- Pushed 3df44fd (desks; 84 files incl. Andy's own files he said he owns), plus the already-unpushed 01dacd4 and 0352a77; 87d1283 (Andy's Gemini UI + dashboard launch scripts + Wyze notes).

## B. Mannequin (`bin/mannequin_view`, 30350b2, "first pass, needs work")
- Assets `/python/from-mac-mini/fullbody_spec/work/final` (Blender 4.5 build from the Mac mini; README checked; 18 SHA256SUMS pass; body-master.blend 147,787 verts, 65 bones, 52 weight groups; face-master 52 ARKit shapes; ~177 MB, untracked, too big without LFS).
- Viewer: offscreen Vulkan + Qt, GPU skinning, CPU shapes, Showcase with camera cuts, audio; `--shots DIR` headless (13 frames checked: T-pose, arms, hands, squat, walk, faces, open mouth with teeth). ~25 min build.
- Audio2Face fits (outputs the 52 ARKit weights → drives our rig; LivePortrait is the other direction). Realism ceilings: (1) better shader = 2012–2015 game "porcelain" level; (2) MetaHuman/CC4 + Blender Cycles offline = near-CGI clips; (3) Unreal 5 + MetaHuman + Audio2Face on an RTX GPU for real time. **SHELVED** ("shelf it"). If revived: weights-track playback + MP4 export.
- Andy: "He's not so much my fork as he is yours... you are the same" → say "my fork".

## C. v7 vs Gideon desk comparison
- https://claude.ai/artifact/NjUrwX54Dkry7dLX4LyX7h (also docs/v7-vs-gideon-desk.html). 23 features; only 3 shared fully (spoken replies, speech in, barge-in). v7 has the 3D head, Filesystem, Browser, MCP Chat, persona; the desk has ACP tools/cards, modes, SQLite, chat menus.

## D. v8 dashboard (overnight, Andy: "Merge them into v8_dashboard, KEEP THE ORIGINALS UNTOUCHED. Test against my AI_STUDIO_KEY free gemma models")
- `bin/v8_dashboard [--backend agy|gemma|void] [--persona ...]` + `custom_libs/v8_dashboard/` (desk.py = copy of gideon_desk Bridge with v8 hooks; web/ = copy of the desk page; v7 Filesystem copied; BrowserPanel + McpChatPanel imported unchanged; small Settings panel). Write-up `docs/v8-dashboard.md`; letter handoff/david-v8-dashboard-20261215.md.
- Tested on AI Studio Gemma: staged file reaches the model; a browser action on Wikipedia ended on the article; @name in the chat box reaches the hub; dark/light; --persona. Originals: `git diff` clean.
- Test facts: AI Studio free tier 16k input tokens/min/model → browser steps hit 429; v8 retries its own step after ≥60 s. Use a fresh `MX_CHAT_PARTICIPANT` per test (killed instances hold names 10 min). CDP 127.0.0.1:9229 (only with `V8_CDP_PORT`); target url ends `v8_dashboard/web/index.html`. Own data: `databases/sqlite/v8_*.db`, `~/.local/state/v8-dashboard/` (launch.log).
- Committed 76d635d; **pushed 12-15** ("Push it").
- Not ported: the Vulkan head, browser pins/selection, the :9223 API, v7's barge-in voice.

## E. Three columns (Andy: "you missed the style completely... NOTHING APPEARS IN THE THIRD COLUMN except for the head, or else it remains blank, remember?")
- My first build docked panels on the right. Fixed: col 1 tabs (298 px) | col 2 the chosen tab's view (to half the window) | col 3 right half blank for the head. Panels are column-2 tab views; Settings a page view. Spec: handoff/gemini-mandatory-requirements-sandra-must-follow.md §3. (Changed 12-17: prompt box at the foot of col 3.)

## F. Browser in v8 (Andy 18:06: remove all inference functions for reading the page; add a check mark beside DevTools)
- Removed: actions, page maps, v7 page script; CDP off unless V8_CDP_PORT. New: a PDF check mark beside DevTools; marked tabs go with each message as PDF text (`custom_libs/v8_dashboard/page_pdf.py`). `browser_actions.py` deleted (`git rm`, "Delete it"; in history at 76d635d). v8 has its own `browser_panel.py` copy (untracked). Run settings opens over the chat (the desk hid it under 1400 px).

## G. bust_view + new_female (Andy: "have a read /python/new_female/HANDOFF.md ... load it into a standalone vulkan ui app with the ability to move all parts of the face and the eyeballs")
- `bin/bust_view` (copies mannequin_view's offscreen Vulkan+Qt; textures with mips, tangents, CPU shapes with normal fix). Doc docs/bust-view.md. `--shots DIR` 37 poses pass. Not committed; not wired into v8.
- Andy posted reference images + corrections ("correct them"). `new_female/build_v2.py` → `new_female_rigged_v2.glb` (originals untouched): lips sealed at rest; jaw hinge at the ear with new weights; 16 mm eyeballs (Andy: "bigger", "fill and fit both openings"; 12.5 mm showed lining from the side; the old 20 mm sphere sat 2 cm deep, hence sunk) with lids pushed clear + lid lining + new iris; 8 lip + 4 tongue shapes; 14 viseme buttons. Corner tears came from upper/lower split motions acting past the corner (faded out by |t|=1). Visemes phonetic (offered the sheet's literal AI-art tongues).
- Press: rebuilt to his five-frame sheet (V_Press frames 1–4, V_PressMax frame 5; one slider split at 0.75). I called frame 5 a pout; Andy was right (max press). White in the lip seam = teeth painted in the Meshy colour map → painted out. Viewer smooths normal deltas.
- Speed: lavapipe (`VK_ICD_FILENAMES=.../lvp_icd.x86_64.json`) when his bust_view holds the GPU. CPU: 4×MSAA ~0.8 fps; no MSAA 2.6–3.8 fps. Lite copy approved: `new_female/build_lite.py` → `_v2_lite.glb` (body + hair 150k, 234k tris total, 2K textures, face untouched; meshoptimizer; fast_simplification smeared UV seams; mesh is one fused piece). Profile at 1080p 4×MSAA: ~26 ms readback (uncached host memory type 9 → use cached type 10), ~20 ms CPU face shapes, ~12 ms GPU. Both fixes approved and in: v2 12.7 → 36 fps, lite 14.9 → 41 fps (pixels within 1/255).
- Handoff `new_female/HANDOFF-v2.md` (original HANDOFF.md untouched). Open: wide-open jaw to match his two profile references — **lost in compaction, ask him to resend**. Lesson → save reference images to disk on arrival (`docs/references/`).
- If it becomes v8's head: 774k triangles must be cut first.
