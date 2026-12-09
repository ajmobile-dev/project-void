# Face work: plan and handoff (written 2026-12-08 by David)

Andy approved this plan on 2026-12-08 ("start the work"). Each step runs in its own fresh session to save usage.
Read this file first; it replaces the long conversation that produced it.

## Goal
One reusable face component that controls ALL movement of a head's face and head pose, works on raw (unrigged)
GLBs and on rigged ones, runs standalone or as a drop-in for the dashboard's avatar view, and is reused across
the models in `/python/glb_models/` without recoding.

## Hard rules
- **No more Meshy generation or retexture, ever.** Work only with models already on disk.
- **Never write to a source GLB.** All changes are made in memory when the viewer loads. A "baked copy" written
  beside the original is allowed later, and only on Andy's word.
- Work inside `/python`. Commit only on Andy's word, sign commit subjects `[David]`, and stage only our own
  files. `meshy_workspace/` is untracked so far.
- Andy watches quota, so keep replies short. Show results as rendered check images (use `--shots`) before
  claiming anything works.
- Target machine is **zeus** (i5-8600K, 37 GB RAM, Radeon RX 560, Vulkan via Mesa RADV). The ThinkPad
  (Quadro M600M, 2 GB) is the strain test. Andy has more GPUs if needed.

## Moved 12-08 (David, not committed)
- facekit now lives in `/python/custom_libs/facekit/`, which is on PYTHONPATH, so `python -m facekit.app` runs from
  any folder. It carries its own copies of the dashboard's renderer, animation and viseme modules plus shaders in
  `facekit/engine/`, so it needs nothing from `/python/workspace` or this folder.
- Models: Andy moved them to `/python/glb_models/`. Default model: `$FACEKIT_MODEL`, else
  `/python/glb_models/smooth_head_onyx_black.glb`.
- Hand-made profiles and lasso edits sit next to the GLB (`<model>.profile.json`, `.edits.json`), or in
  `$FACEKIT_PROFILES`. The detection cache is `~/.cache/facekit`.
- Check images moved to `facekit_checks/` here.
- Tested after the move: app and client by path, upload, descriptor and Polly; app `--cpu`; dashboard `--facekit`
  onyx (MBP [3,3,2,4,3,4,3]); dashboard old path on the GPU and with `--cpu` (MSAA x1).

## What exists
- `/python/glb_models/smooth_head_onyx_black.glb` is the test head, copied from r-mbp, sha unchanged.
  - One closed mesh: 829,417 verts (796,829 welded) and 1,593,654 tris. Every edge is shared by two triangles,
    so there are **no holes**.
  - No skin, morphs or animation.
  - Material: base JPG, MR and normal PNG, metallic 1.0. Head faces +Z, Y up, bounds ±0.622 / ±1.0 / ±0.716.
- `/python/custom_libs/facekit/features.py` finds features from the sculpt via a front depth grid (0.0015 cell) and its
  Laplacian:
  - eye openings are the crease ring around each eyeball
  - eyeball spheres: centres (±0.210, 0.251, 0.392), R 0.089
  - lip seam: a groove, x ±0.177, y ≈ −0.22
  - Results are cached in `~/.cache/facekit/*.features.json`.
  - The search windows are hard-coded for this head size; the per-model profile is meant to replace them.
- `/python/custom_libs/facekit/rig.py` builds 12 in-memory morph targets with position and normal deltas:
  - `blink_L/R` rotates the lids about the eyeball centre
  - `jaw_open` rotates about a hinge at (0, 0.02, −0.02), 0.22 rad
  - `lips_part`, `smile_L/R`, `frown_L/R`, `pucker`, `brow_up_L/R`, `brow_down`
  - L means the model's left (+X).
- `/python/meshy_workspace/vulkan_viewer/raw_view.py` is the viewer:
  - `facekit/renderer.py` `HeadRenderer` subclasses `facekit/engine/vulkan_meshy_renderer.py` `MeshyModelRenderer`; it attaches
    the morphs before `_model` is set, because the renderer starts as soon as `_model` exists.
  - It has overlays (grid, eyeball centres, eye axis, gaze rings and ray, openings, upper and lower lip lines),
    a control panel with sliders, and `--shots <dir>` for offscreen check images.
  - Overlay points follow the morphs through their nearest vertex (cKDTree).
- Renderer facts:
  - Morphs are stored dense: T × V × 2 × vec4, about 26.5 MB per target on this head, MAX_MORPHS = 16.
  - The index and vertex buffers are device-local, uploaded once through `_buffer_device_local`. To change one
    later, copy through a staging buffer with `vkCmdCopyBuffer` using dstOffset (pattern in that function).
  - The camera math is in `_write_ubo`, and `FaceRenderer.camera()` mirrors it.
- Reference from Andy:
  - The screencast `/python/Videos/Screencasts/Screencast_20261208_041002.webm` (27 s) is already tiled into
    `/tmp/claude-1000/s/530986496017/scratchpad/screencast_sheet.png` (may be gone after a reboot; re-extract
    with ffmpeg).
  - The images are in the conversation only. They are described in the steps below.

## Known bugs Andy wants fixed
1. **Mouth.** `lips_part` and `jaw_open` stretch a sheet of triangles across the closed seam: vertical streaks
   from the front, and a filled "curtain" from the side.
   Target (Andy's reference images):
   - The strip along the seam is removed.
   - The lips roll smoothly inward at their inner edges.
   - Both corners close in rounded points.
   - At full open the whole mouth reads as an **empty, solid black cavity**, from the front and from both
     profiles (the lower lip pulled down and forward, the upper lip curling in).
   - `lips_part` is the first stage of the jaw opening.
2. **Eyes.**
   - The blink looked "pinched from the outer corners, eyeball visible in the middle". Andy found the main
     cause: the **lower lid rim is painted light grey** (a fibrous band across each eye) and reads as eyeball.
   - Target: dark skin right up to a thin rim at the opening (Andy's image).
   - Fix: repaint that band in memory (texels on the lower lid between the opening outline and the cheek that
     are light, taking the local lid colour, keeping detail and the skin's MR), with a "Lid band" toggle. Then
     re-check the blink in close-ups.
   - Andy also wants to **edit the eye-opening curves** (drag points; the blink is rebuilt from them) and a
     **freehand lasso to remove a section** (viewer-only, undo, saved). These also serve as the per-model
     calibration tools.

## Fallback rule (Andy, 12-08)
If a model gives trouble (a texture problem or a detection failure that isn't quick to fix), don't sink time
into it. Show it in the renderer's existing wireframe mode (`mode="wire"`: bright blue, hidden lines removed,
animated data flow) with effects, and move on. The face motions still apply, so the wireframe moves.

## Andy's reference images: `/python/meshy_workspace/reference/` (look at these, they are the spec)
- `eyes_open_current_lid_band.png` / `eyes_open_target.webp`: the open eye with no light band on the lower
  lid; dark skin runs up to a thin rim.
- `eyes_closed_current.png` / `eyes_closed_target.webp`: the closed-eye target.
  - The smooth, dark upper lid domes over the eye and meets the lower lid in one thin, gently curved line.
  - A faint bright rim shows along that line.
  - It is slightly higher toward the outer corner, with a soft crease at each corner.
  - No light band, no visible eyeball, no bunching or ridges above the lid.
- `mouth_*`: the step 1 mouth references (strip to remove, open front, both profiles).

## Steps (one fresh session each)
Andy (12-08): the smooth_head models are the same model in different colours, so a successful fix on onyx is
the template for all of them (see step 5).

1. **Mouth.**
   - Cut the seam strip: find it with the triangles that stretch under `jaw_open`, or a band around the seam
     line, and make them degenerate in the index buffer.
   - Roll the lip edges inward with morph deltas.
   - Add a dark mouth pocket: append generated geometry in memory with UVs pointing at a near-black texel and
     high roughness; its lower half follows the jaw.
   - Re-tune the jaw so `lips_part` leads into a full open like Andy's profiles.
   - Done when `--shots` show front, ¾ and both profiles at 0.3, 0.6 and 1.0 matching the target. Then
     relaunch the viewer for Andy.
2. **Eyes.**
   - Do the lid-band repaint plus the toggle, and check the blink in close-ups.
   - Then the draggable eye-opening curves, with the blink rebuilt live: re-upload only that target's slice of
     the morph buffer.
   - Then the lasso: degenerate the selected triangles; undo; save to `<model>.edits.json` next to the GLB.
3. **`Face` class.**
   - Extract it from `raw_view.py`, `face_*.py` and the renderer into a vendor-neutral package: no
     `meshy`/`Meshy` names in the new API.
   - Inputs: named channels for everything:
     - head yaw, pitch and roll (the renderer has no roll yet)
     - gaze, blink L/R, jaw, lips_part, smile, frown, pucker and brows
     - viseme weights for speech
   - Calls: `set()`, `set_many()`, `animate(channel, target, seconds)`, `blink()`, `look_at()`.
   - Output: `render(w, h, pose)`, the same shape the dashboard uses now.
   - Per-model profile JSON: auto-detected, then corrected by hand.
   - Rigged GLBs use their own bones and morphs through the same channels.
   - Consider sparse morph storage: only the moved vertices.
   - `FaceView` is the standalone widget.
   - **Status (12-08, David): done, not committed.** Package `/python/custom_libs/facekit/`; see its README.md.
     - `raw_view.py` now runs on it. Its check images match step 2 pixel for pixel.
     - `python -m facekit --check DIR` drives the onyx head and the rigged `avatar_core.glb` through the same
       channels.
     - Gaze uses two eye joints on raw heads. The rigged head has no eye bones or look shapes, so it has no
       gaze.
     - The GPU morph buffer stays dense because the shader is the dashboard's. Each target moves at most
       13 % of the vertices, so a sparse layout would save at least 85 %.
3b. **Standalone app with external control (Andy, 12-08, before step 4).** Status (David): done, not committed.
   - `python -m facekit.app [model]` runs a window plus an HTTP control server (127.0.0.1:8765).
   - Every movement is a JSON command, including `speak`.
   - Events stream over SSE (`/v1/events`).
   - `/python/custom_libs/facekit/client.py` is a stdlib-only client.
   - `speak(descriptor, audio)`:
     - It works like the dashboard's speak: Whisper word times, espeak phonemes, the 14 visemes, and the
       dashboard's MBP, gate, jaw-cap and nod rules.
     - It runs on the Face channels, so raw and rigged heads speak the same way.
     - The descriptor is JSON (text, word times, viseme track or Polly speech marks, expression, queue).
     - The audio is a path or bytes (WAV, PCM, mp3, ogg, flac).
   - Details are in `/python/custom_libs/facekit/README.md`.
4. **Dashboard swap.** `/python/workspace/vulkan_window.py` (4,555 lines) builds `MeshyModelRenderer` at
   about line 3232 and drives lip-sync through `meshy_visemes`. Swap behind a flag, and check that the current
   rigged head (`workspace/meshy_handoff/head/rigged_v2/avatar_core.glb`) still works through the class.
   - **Status (12-08, David): done, not committed.** `vulkan_window.py --facekit` (or `DASHBOARD_FACEKIT=1`)
     builds `facekit.Face` in place of `MeshyModelRenderer`. Speech goes through `Face.speak`, with captions and
     the chat stream fed from Face's word events.
     - New: `--descriptor` and `speak_descriptor()`, and `--cpu`.
     - Without the flag, nothing changed: the qa1 regression matches the old Phase A lines.
     - Tested with `--exit-after-speech` runs: `avatar_core` (qa1, qa3, scarlett) and the default cyborg (qa1,
       qa2 descriptor, Polly marks with no audio). All MBPs closed for at least 3 frames. Screenshot:
       `/python/meshy_workspace/facekit_checks/check_dashboard_facekit.png`.
     - The cyborg keeps its ARKit lip shapes through new fine-lip channels and the "arkit" viseme set
       (`/python/meshy_workspace/facekit_checks/check_cyborg_visemes.png`).
     - The raw onyx head also works inside the dashboard: `--facekit --model /python/glb_models/smooth_head_onyx_black.glb`
       with the scarlett clip. It was ready in about 33 s; captions and the chat stream worked; MBP closed for
       2-6 frames. Screenshot: `/python/meshy_workspace/facekit_checks/check_dashboard_onyx.png`.
     - The dashboard's pose doesn't damp the mouth. The jaw numbers match with and without it (qa1: speech jaw
       mean 0.12, model jaw_open mean 0.06).
5. **Reuse: smooth_head colour variants first.** The four `smooth_*head*` models on r-mbp are one sculpt,
   checked 12-08: all have 796,829 unique positions.
   - `matte`, `onyx_black` and `dark_gray_brows` share bounds ±0.6217 / ±1.0 / ±0.7161.
   - `smooth_chrome_head` is the same shape scaled by about 0.951.
   - Raw vertex counts differ a little (829,399 to 829,417) because of texture-seam splits. So the per-vertex
     morph data is rebuilt per file, which `face_rig` already does from positions.
   - Feature and profile data must be stored in bounds-normalised coordinates so that one profile fits all
     four. Key the profile by welded-shape digest, not by file name.

   Then a different head, as below.
6. **Reuse on a different head.** Run a second model from `/python/glb_models/` (e.g. `Female_Head_Quad_14k.glb`, copied from
   r-mbp:`/Users/python/meshy_workspace/models/`) through detection, profile and class.

## Running
```
/python/.venv/bin/python /python/meshy_workspace/vulkan_viewer/raw_view.py            # window
/python/.venv/bin/python /python/meshy_workspace/vulkan_viewer/raw_view.py --shots DIR  # check images
```
Launch for Andy with `nohup ... < /dev/null > log 2>&1 &`. Never `pkill -f raw_view.py` from a shell whose
own command line contains that text: it kills the shell.
