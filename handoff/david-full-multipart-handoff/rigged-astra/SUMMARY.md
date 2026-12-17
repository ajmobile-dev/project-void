# rigged-astra: summary of work

Written by David (Claude Opus 5.5) for Andy on 2026-12-17. Nothing here is committed to git.

## Contents

| File | What it is |
|---|---|
| `astra-0.glb` | The original Meshy sculpt of Astra: 1,370,411 vertices and 2,574,850 triangles, with base colour, normal and metallic-roughness maps. It is one static mesh: no bones, no shapes, no animation. 105 MB. |
| `astra-1.glb` | The rigged head (formerly `/python/astra/astra-final.glb`, 12-16): 112,699 vertices and 176,954 triangles in 4 meshes (face, tongue and two eyeballs). It has 53 ARKit blend shapes plus 4 gaze shapes per eyeball, and a 2.29 s "Blendshape Preview" animation. No bones. 41.6 MB. |
| `view_astra` | A Vulkan viewer with a motion panel for any GLB (described below). |
| `SUMMARY.md` | This file. |

## Running it

```bash
/python/handoff/david-full-multipart-handoff/rigged-astra/view_astra /python/handoff/david-full-multipart-handoff/rigged-astra/astra-1.glb
```

```bash
/python/handoff/david-full-multipart-handoff/rigged-astra/view_astra /python/handoff/david-full-multipart-handoff/rigged-astra/astra-0.glb
```

- The GLB path is required. With no path it prints usage, and a missing file stops with "no such file".
- **Headless render:** `--screenshot OUT.png` renders one 1000×1000 frame and exits.
- **Starting pose:** `--set NAME=VALUE`, repeatable. It takes any shape name (`jawOpen=1`) and any model control (`turn=40`, `tilt=15`, `roll=20`, `x`, `y`, `z`, `scale=0.8`).
- **Starting angle:** `--yaw DEG`.

## The window

- **Rendering:**
  - Offscreen Vulkan on the Quadro M600M, shown in a Qt window. Qt can't make an OpenGL context on this machine's display.
  - Loading takes about 2 s per file.
  - The viewer is a standalone copy of `/python/bin/glb_box` plus the additions below, so the folder works on its own.
- **Mouse:** left-drag orbits, right- or middle-drag pans, the wheel zooms, and a double-click resets the camera.
- **Keys:** T texture on/off, N normal map on/off, S saves a screenshot next to the GLB, Esc quits.

### Motion panel (right side, every GLB)

1. **Model group:**
   - Sliders: Turn (−180..180°), Tilt (−90..90°), Roll (−180..180°), Move X/Y/Z (±1 model radius) and Scale (0.25–3).
   - Buttons: Auto-spin (about 25°/s) and Reset model.
   - Everything moves around the model's centre. The lights stay with the camera, so the shading changes as the model turns.
2. **Shape groups:** these appear only when the file has shapes, i.e. astra-1.
   - The groups are Eyes, Jaw, Mouth, Brows, Cheeks & nose, and Tongue, each with one 0–1 slider per shape.
   - Shapes with the same name on the face, tongue and eyeballs move together. Gaze sliders, for example, turn the eyeballs too.
   - Shapes are applied on the CPU from the GLB's sparse targets.
   - Normals are corrected where the surface moves: the authored normals are adjusted by how much the geometry's normals changed.
3. **Play preview:** loops the GLB's own animation, and the sliders follow it. **Reset all** zeroes every shape and the model.

## What was verified

- **Headless renders checked by eye:**
  - Rest pose of both files.
  - astra-1 with the jaw open, a left blink, a right smile and inner brows raised.
  - astra-1 with the tongue out and a sideways gaze.
  - astra-0 turned, tilted and scaled.
  - astra-1 rolled and moved, with the jaw open.
- **Offscreen windows:** each file's full window, panel included, ran for 40 s without errors.
- **Your run:** you opened astra-0 in the window, and it loaded cleanly.
- **Not verified by me:** dragging the sliders, Play and Auto-spin in a window on your screen.

## Known limits

- **One set of textures:** every part uses the first material's maps. In astra-1 the eyes and the inside of the mouth therefore render light grey instead of their own colours ("Eyes • Charcoal iris" and "Mouth • Interior").
- **No bones or skinning:** neither file has bones, so the shape sliders and the whole-model transform are all that can move.
- **astra-0 is heavy:** at 1.37 M vertices it is slower to orbit than astra-1.

## History

- **12-16:** I rigged an earlier build of the same Astra sculpt (stage A/B/C, in `/python/workspace/astra/`) to the four-phase SPEC, through Stephen's QA. Build 44e4ac5c passed. `/python/bin/astra_view` is the viewer for that build and its jaw/blink controls.
  - astra-1 is a different rig: ARKit blend shapes, marked InstaRig. I believe it's your final export; its origin isn't recorded here.
- **12-17:**
  1. Created `view_astra` as a copy of glb_box.
  2. Added the shape panel and preview playback.
  3. Made the GLB path a required parameter after you renamed the files.
  4. Added the Model group so both files get a motion panel.

The full multipart handoff for everything else is in `../00-INDEX.md`.
