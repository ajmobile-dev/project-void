# 13 · 12-08 → 12-09 · FACEKIT (Face class), v7 DASHBOARD (v6 parity), HEAD STYLES, VOICE → HEAD
Part 13/26 · as David

## A. Five-step face plan (Andy approved 12-08; brief `/python/meshy_workspace/FACE-PLAN.md`)
1. mouth cavity; 2. eyes (lid band, editable curves, lasso); 3. reusable vendor-neutral `Face` class with channels for all face/head movement; 4. swap it into the dashboard behind a flag; 5. reuse on a second model (smooth_head colour variants). Steps 1–4 and 3b were done. Never write to source GLBs; show `--shots` check images before claiming a fix.
- Face: 35 named channels (head turn/tilt/roll, gaze, blink L/R, squint, wide, brows, jaw, lips part, mouth close, smile, frown, pucker, funnel, 14 visemes).
- **facekit moved** to `/python/custom_libs/facekit/` (Face, FaceView, README.md, `engine/` with its own copies of vulkan_meshy_renderer.py, meshy_animation.py, meshy_visemes.py and shaders). Runs from any folder. Models in `/python/glb_models/`; profiles next to each GLB; detection cache ~/.cache/facekit.
- Standalone app: `python -m facekit.app [GLB] [--port 8765 --cpu --wander --no-idle --low-mem --token T]`, launcher `/python/bin/facekit-app` (sets PYTHONPATH itself). HTTP control at `http://127.0.0.1:8765/v1/`, including `speak(descriptor JSON, audio path or bytes)`; `client.py`. Keys: drag turns, scroll zooms, W wireframe, Space blink, R replay speech, Esc stop. Optional `.pth` file recommended for importability.
- `--cpu` = Mesa lavapipe (llvmpipe): avatar_core with MSAA off 15.6 fps at 720×900; with 4× MSAA 1.5 fps.
- Step 4: `vulkan_window.py --facekit`; default unchanged (old qa1 lip-sync test identical). Onyx in dashboard: ready in ~33 s (20 s face build); every M/B/P closed the lips for 2–6 frames.
- The ThinkPad GPU can't hold raw_view and the app at once (2 GiB, ~886 MiB desktop). A second dashboard → VkErrorOutOfDeviceMemory.
- Committed 36dc575 (facekit + viewer) on 12-08/09.

## B. Dashboard v6 parity (ff4e331, then 767398c = `bin/v7_dashboard`, 68976c2)
- Compared v6 (1,881 lines: Pyro broker + conversation service, TTSServer streaming, barge-in, mic STT, LivePortrait face over Pyro `-f` streaming TTS to `convert2face`) with the Vulkan dashboard.
- Built in the dashboard: text chat to the zeus broker (BrokerChat worker; red errors; "Hello. I am Delores." in 6.6 s with `--pyro_host PYRO:void@zeus:3180 --instructions core-persona-1.json --user Andy --name Delores`); `--instructions` persona; dropped documents (Filesystem tab drop area or double-click; text/PDF/Word → text; following v6); speech in (mic toggle, whisper tiny.en, phrases cut at pauses); load spinner + progress bar in the top bar; speech out (v6 TTSServer/SpeechPlayer/BargeIn, `--voice`/`--no_tts`/`--barge_in`).
- Persona traits: ON HOLD (Andy, 12-08; open-items.md "On hold (dashboard)"). Parity PDF sent to his phone.
- 767398c: the dashboard became `bin/v7_dashboard`; facekit always on; default head glb_models onyx (`--head` / `$V7_HEAD`); `--name` default Void; `--voice` default alba; default broker session `<host>-v7` (the old `<host>-dashboard` holds Delores test history). Test sessions: `--client_id <host>-v7-test`.
- Launch config found: LLAMA_SERVER_URL=http://127.0.0.1:8080 in bin/write_ajmobile_env.sh; CPU build 12648 in /python/archived_11282026/llama_cpp_libs/bin/.

## C. Head rendering fixes + styles + voice (b85b1ea, 12-09) — full detail in gemini-in-requests/david-handoff.md §3–7
- Clean transparent mouth cavity: in renderer.py `_wire()` triangles touching pocket verts (after the head's own verts) are split off and drawn as fill only (transparent, writes depth).
- No jagged lips: wire.py `wire_tris()` with fast_simplification 0.2: weld UV seams (round 1e6), preserve_border=True, return_collapses=True + replay_simplification for an exact old→new map; cache key `wire3-{h}-{budget}.npy`. Stale ~/.cache/facekit caches: delete only on Andy's yes.
- Transparent eye sockets: shaders meshy_wire2_fill.frag / meshy_wire2.frag (shared meshy_wire2_eyes.glsl) output premultiplied `vec4(eye, eye.r)`. `.glsl` includes need a manual glslc recompile; .spv files are committed.
- MBP lip press: rig.py TARGETS `mouth_close` + `press` (all 16 morph slots used). drive(): `seal = clip(mouth_close/jaw_open,0,1); lips_part *= 1-seal; mouth_close = jaw_open*seal`. channels.py viseme MBP = {mouth_close 0.3, press 0.5}. Not watched live by Andy.
- **Styles** (Andy: "pre extract and save the color-mappings ... apply them to the onyx glb during runtime"; verdict "Very nice"): `bin/extract_head_styles [--force] [--mesh ...] [GLB ...]` → `glb_models/styles/<style>/{base,mr,normal}{,_clean}.png` + style.json. Styles onyx_black, chrome, dark_gray_brows, matte. `HeadRenderer.apply_style(folder)` re-uploads in place (`_reupload`), ~200 MB RAM per cached style. Thumbnails 256 px in ~/.cache/facekit/thumbs (THUMB_VERSION); click or Ctrl+Up/Down; saved in settings.
- **Voice → head** (`speech_player.py` on_part hook, off by default so v6 is unchanged; `facekit/speech.py` "t0" offset; v7 `_say/_say_stop`, `_head_say`, `_hold_reply_end`, `_head_sentence_done`; `Face.speak({"text","audio":{"format":"pcm"},"play_audio":False,"transcribe":False,"queue":True,"t0"})`). Chat fade-in restored (my ff4e331 regression): CSS `.model-body .sw` + `@keyframes sw-in` 460 ms blur→sharp, 45 ms stagger. Verified twice against zeus. Andy asked for a credit adjustment; I can't change billing (pointed to Anthropic support).
- Dev mode removed entirely ("that was a temporary assist"). Leftovers: `_pending_head`, unused keep_cpu/suspend(); remove only if asked.
- Open (only if asked): recheck avatar_core/cyborg vs the cavity/eye/simplifier/MBP changes; fade with --no_tts; measure the first-sentence delay; Andy to watch MBP live.

## D. Andy said "Goodnight" 12-09 after asking to commit only the heads he added (onyx, the cyborg, "cal the one with the hair eve"). I am the only one touching anything outside those heads after his directory changes.
