# 21 · 12-16 (evening) · v8 FIXES, ALL THREE DESKS → v8, MIC/LIVE SWITCH, COLUMN WIDTHS, PROMPT RESTYLE, + FILES, THINKING LEVELS
Part 21/26 · as David · NOTHING committed

## A. v8 bugs
- Stop/Escape/new-chat-while-busy did nothing: the uncommitted 12-15 desk.py edits dropped the `@Slot()` on `cancel` (log: `bridge.cancel is not a function`). Restored; checked the other 32 page-called functions.
- Mic stopped after a barge-in: the hands-free loop called cancel, failed inside the loop before it scheduled its next pass. Fix in web/app.js: schedule the next pass FIRST, wrap the work; errors log "listener error" and the mic keeps listening. Same hardening applied to the shared `custom_libs/gideon_desk/app.js` (Andy: "Yes, harden it"; backup `/tmp/claude-1000/s/582507194939/scratchpad/gideon_app.js.bak`).
- Log after: 9 recordings 13:35–13:41, 4 held no speech (room noise or reply leak → "Didn't catch that"); 3× AI Studio 429.
- Restored lost effects (Andy: "all text that appears in the webview should..."): v7's word fade (blur→sharp ~0.5 s, 45 ms stagger, shortened on fast streams; formatting kept; old chats render at once) + thinking box starts open labelled "Thinking". Desks too ("Yes, the desks too": shared app.js + each desk's own app.css — gideon_desk, gemma_desk, void_desk).
- Andy asked (answered, no work): could the webview look be done in Vulkan? → Qt Quick/QML (already Vulkan-backed) rather than raw Vulkan (text layout, markdown, selection, IME, accessibility = months); Chromium in the Void desk ≈740 MB. Android/iOS? → not as-is (PySide6 + QtWebEngine absent on mobile; agy desktop-only; iOS forbids spawning), but the page is already a web page over a small JSON bridge → a thin client is straightforward.
- Where v8 points: `--backend gemma` = Google AI Studio (models used that day: gemini-4-hydrogen ×3 in the first run; gemma-4-31b-it; gemma-4-26b-a4b-it). Default gemma-4-31b-it (gemma_engine.py:44). No flag = agy. MCP Chat → hub 127.0.0.1:18766.

## B. Desks become v8 (Andy: "upgrade the void desktop with v8 dashboard", then the same for Gemini and AI Studio; "keep them labeled")
- `bin/void_desk` = `v8_dashboard --backend void`; `bin/gemma_desk` = `--backend gemma`; new `bin/gemini_desk` (+ "Gemini Desk" menu entry) = `--backend agy`. Old windows still: `bin/gideon_desk --backend agy|gemma|void`.
- v8 shares the desks' chat files (`DB_FILES`: gemini.db, ai_studio.db, void.db); v8_gemma.db chats copied into ai_studio.db (backup `ai_studio.db.bak-20261216`). Every back end starts dark (theme switchable per session). Labels gemini / ai_studio / void in the header tag and window title. AI Studio starts on gemma-4-31b-it (`GEMMA_DESK_MODEL=` empty gives the picker; Andy: "Yes, gemma-4-31b-it"). Tests: "gemini ok", "ai studio ok", "void ok"; "7 times 6 is 42."
- Never run old and new Void windows together (both start the same local servers).

## C. Mic ⇄ live (Andy: all mic toggles reflect the mic state and toggle "enable live")
- "Enable live" = the Hands-free switch ("Listen all the time"). Mic button and Hands-free are one switch on all boards; if the mic can't open, both switch off. States: blue live+waiting, red hearing speech, pulsing transcribing; hover tells you.

## D. Column widths
- "expand the width of the second by an inch": real inch from the screen's physical size (128 px on this 1920 screen) → `EXTRA_INCHES` in bin/v8_dashboard; chat ends at 1,088 px. Then "DASHBOARD TAB CHAT ONLY... by an inch" → Dashboard = half + 2 in (1,216 px); other tabs half + 1 in. Chat-history list kept folded at start (☰ opens it). Backups `/tmp/claude-1000/s/582507194939/v8_dashboard.precol` etc.

## E. Prompt box restyle (Andy's two reference images → `docs/references/v8-prompt/`)
- Idle: top row "This computer │ python │ Ask first (shaded) ···" left; mic, voice chip, Echo (click the word to toggle) + short slider right. Middle: larger text. Bottom: **+**, model menu, Thinking chip, light **Run ⌄** (Run ↔ Stop). Listening: violet glow, red mic, wave under the text. Backups `v8_index.html.preprompt`, `v8_app.css.preprompt`, `v8_app.js.preprompt` in /tmp/claude-1000/s/582507194939/.
- "Yes, wire both": **+** opens a file picker; chips above the text box with ×; staged files go with the next message once per chat (same list as the Filesystem tab). **Thinking** menu lists only what each back end accepts: gemini Low/Medium/High/Extra (Low 171 tokens 3 s; High 2,007 tokens 11 s); ai_studio Gemma Off/High (Off 2 s; High 5 s); ai_studio Gemini models Low/Medium/High (verified by calling AI Studio directly); void Low/Medium/High (each level change reloads the local model).
- I clicked + once to check the picker without telling Andy first; Andy had picked `wyzecp1.md` and it was staged on the AI Studio board; his 18:37 message with it succeeded; board closed 18:38 with no errors.
