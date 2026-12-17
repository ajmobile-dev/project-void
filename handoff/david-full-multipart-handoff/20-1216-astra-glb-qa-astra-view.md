# 20 · 12-16 (morning → afternoon) · ASTRA GLB RIG (with Stephen QA) + astra_view
Part 20/26 · as David · NOTHING committed

## A. Brief
- Andy 12-16 09:35: "In this order 1) ready yourself to work on the glb file using the instructions located in the image file next to it in /python/astra/ to get it fully [rigged] 2) [join the queue for Stephen]". "he is stephen now" (a GPT session renamed Stephen). Earlier ("brief yourself on the other thread"): a separate side session "Image generation with pressed lips" works on a different head in `/python/subject/` (subject_rigged.glb, build_eyes.py → subject_rigged_eyes.glb; Meshy repair spec Step 3 smoothing left dark scratches; brows repainted). My files were in `/python/new_female/` — no overlap.
- Files now: `/python/workspace/astra/` (moved there; `/python/astra/` holds only `astra-final.glb`, 41.6 MB, 12-16 15:24, likely Andy's final export):
  - `Meshy_AI_Astra_Synthetic_Humanoid_Standard_20261216_image-to-3d-texture.glb` (original, untouched)
  - `Meshy_AI_Blender Rigging Markdown Documentation.png` (the instruction image)
  - `SPEC.md` (my transcription), `build/work/` (stages A/B/C .blend/.glb, landmarks, `astra_stageC_controls.json`, renders), `qa/`.
- Source mesh: one solid sculpted bust, 1.37 M verts / 2.57 M tris, colour/normal/roughness maps, no bones/shapes/eyes/teeth/tongue; eyes and lips sculpted closed. Not in real units (1.9 units tall) → scale derived from the face before using spec mm.

## B. SPEC.md (Andy: "execute exactly as outlined")
- Phase 1 jaw: bone `Jaw` parented to `Head` (keep offset), pivot at the TMJ condyle (anterior to the ear canal), local X pitch 0–42°. Lower teeth + tongue to Jaw; lower jaw + lips skinned with a smooth gradient toward the chin. Shape keys: Basis (neutral, clear unsealed lip seam), LipPress (0.0 mm aperture), JawPart (8°, 3.0 mm), JawOpen (42°, 36.0 mm, exposing arches + cavity).
- Phase 2 eyes: knife-cut the palpebral fissure, delete interior, 4–6 concentric quad loops, keep canthus alignment; UV sphere 32×32, Ø 24.0 mm, rotation centre 11.0 mm behind the anterior lid margin; cornea bulge 1.8 mm, iris Ø 11.8 mm; lid thickness 1.0 mm, clearance 0.3 mm.
- Phase 3: Eye_L/Eye_R bones and an 80/20 blink (upper/lower lid). Phase 4: GLB export check.

## C. Stephen QA overrides (told Andy where QA differs from SPEC)
- Jaw 18° for the 12 mm opening, 42° for 36 mm max; lips 12.6 mm; forward-and-down jaw slide at wide opening; lower teeth 1 mm further back.

## D. Results
- **Build 44e4ac5c PASSED Stephen's QA**: cavity vs head + dental at all 14 jaw samples, all 5 lip metrics, 85 jaw transform samples through the GLB. Kept for regression in `build/work/rev_44e4ac5c/` with its scripts.
- Newer build (3c7596f5 / 1f0d7a0d per Stephen): the hair-on-jaw-skin pair 770241/770815 is gone (nearby hair and skin share one jaw weight). Skin self-intersection pairs 17@.5, 16@.75, 11@.875, 10@1 (9 at every pose are the old right-eye pairs). Dental clean; lip metrics exact.
- Stephen's notes (unactioned, usage limit hit 13:04): new skin intersections between jaw .575–.675 (146/166/171/168/85 pairs excl. 9 neutral), at .625 reaching 43.3 mm lateral / 33.7 mm above the seam → smooth jaw influence near the corners (and beyond); one pair at full open (~34 mm lateral, 20 mm above); retest in-betweens; keep teeth clearance.
- Still open: cheek fold beside the mouth corners at .55–.7 (I measured 180 pairs at .625); upper lip dips between individual upper teeth from slightly parted to full (one attempt pushed the lip into the teeth; undone); corneas poke through both lids ~0.3 mm with sideways gaze in all 6 of Stephen's tests (needs gaze correctives that work with blinks); renders Stephen asked for (dimmer light near the mouth; straight front at all 5 jaw positions, true side, low view at full open showing the upper teeth). Renders D_sheet.jpg / E_pair.jpg were too bright (>60% near-white).
- Watcher left OFF at the usage limit (each message would wake me).

## E. Viewing
- Blender viewer copy `build/work/astra_stageC_view.blend` (build files unchanged): select Astra_Rig → Object tab → Custom Properties → drag `jaw` 0..1 (drives the bone, the slide and all correctives; `jaw_deg` is driven, don't edit). Astra_Head → Shape Keys: LipPress, LipsSource, Blink_L, Blink_R.
- `bin/astra_view` (new, uncommitted): Vulkan window via glb_box's renderer; loads `astra/build/work/astra_stageC.glb` (path from then; now under workspace/astra); sliders mouth open / lip press / blink L/R; presets 0, .25, .5, .625, .75, 1; cameras face, mouth, 3/4 mouth, low, profile; exposure; reset. Mouse orbit/pan/zoom, double-click reset. Keys F/M/P/T/S/Esc. ~0.3 s per slider update. Matches Blender within 0.006 mm at 0/.3/.625/1. Related: `bin/glb_box` (untracked).
- Andy then: "ok. lets move on" (18:14) → v8 dashboard.
