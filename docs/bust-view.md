# bust_view: the rigged female bust in a Vulkan window

`bin/bust_view` (2026-12-15) opens `new_female/new_female_rigged_v2.glb` (see below; `--glb` opens another,
such as the delivered `new_female_rigged.glb`) in its own window and puts every control of the rig on a side panel. It is standalone: no dashboard, broker or hub.

```bash
bin/bust_view
```

## Controls

| Group | Controls |
|---|---|
| Mouth | Lips closed; Smile, Frown, Upper lip up (L and R) |
| Eyelids and brows | Blink, Brow up, Brow down (L and R) |
| Cheeks | Cheek raise (L and R) |
| Jaw | Open 0–30°, Sideways ±8° |
| Eyeballs | each eye left/right ±35° and down/up ±25°; "Move both eyes together"; "Eyes follow the cursor" |
| Head, Neck | Turn, Nod, Tilt |
| Chest | Turn, Lean |
| Life and view | Auto blink, Idle eye darts, normal map on/off, Face / ¾ / Profile / Bust cameras, Save screenshot |

- **Left and right.** L and R in the shape names are her own sides; "Mirror left and right" (on by default)
  moves both. Bone sliders move the part toward the side of the screen you drag to when she faces you.
- **Presets** set the face shapes and the jaw only (head, neck and eyes stay): Rest, Lips closed, Smile, Big smile,
  Angry, Sad, Surprised, Wink, Sneer, Talk "ah".
- **Mouse:** left drag orbits, right or middle drag pans, wheel zooms, double-click resets the view.
- **Keys:** F face, B bust, R reset, S screenshot (to `new_female/view_shots/`), Esc quit.

## How it renders

- Offscreen Vulkan with 4x MSAA, shown in a Qt window, like `bin/mannequin_view`.
- All 31 meshes are drawn in one call (566,185 vertices, 774,426 triangles). The six bones are skinned on the GPU.
- The 15 shapes are mixed on the CPU over the 23,760 face vertices only, and the face normals are corrected for
  each pose.
- Materials:
  - the Meshy colour, normal and roughness maps, with tangents worked out at load;
  - the iris texture;
  - flat colours for the teeth, gums, tongue and mouth lining.
- Three fixed studio lights.
- Speed on this ThinkPad's Quadro M600M, 4× MSAA, face moving every frame (render and readback only, without the
  window's own drawing): v2 38 fps at 1100 × 1000 and 36 fps at 1920 × 1080; the lite copy 49 and 41 fps. It loads
  in about 3 s. Two things keep it there: the frame is read back through cached host memory (the uncached kind cost
  ~25 ms at 1080p), and when shapes move only the normals within reach of a moved vertex are recomputed (one ring,
  plus the 8 smoothing passes); that region is worked out once per set of active shapes and cached.

## Checks

```bash
bin/bust_view --shots /tmp/bust-shots
```

- **What it renders:** 37 poses and a `sheet.jpg`:
  - rest;
  - each of the 15 shapes at 1;
  - the jaw open and sideways;
  - the eyes left, right, up, down and crossed;
  - the head turned, nodded and tilted;
  - the neck and chest turned;
  - every preset.
- **Result:** checked on 12-15, and every control moved the right part.
- **`--screenshot FILE`:** saves a grab of the window.

## The v2 model (corrections from Andy's reference images, 12-15)

`new_female/build_v2.py` makes `new_female_rigged_v2.glb` from the delivered GLB in about 6 s. The delivered GLB
and .blend are not touched, and the .blend does not have these changes.

- **Rest pose:** the lips are sealed (one soft line, no teeth). Teeth, gums and tongue sit 5.5 mm further back.
  The old MouthClose shape is gone.
- **Jaw:** it hinges in front of the ear, not at the mouth. The jaw weights are rebuilt so the chin and lower lip
  follow, the cheeks and upper lip stay, and the skin under the chin stretches. The slider range is now 0–25°.
- **Eyes:** 16 mm eyeballs (the delivered ones were 20 mm and sat 2 cm deep), each centred on its own lid opening
  with its front about 1.5 mm behind the lid edge and a small corneal bulge, so the white and iris fill the opening
  from the front, the side and 3/4. Lid skin that the bigger ball would poke through is moved out (at most
  2.9 mm), at rest and in the blink and brow shapes. There is a new iris texture (`new_female/iris_v2.png`) and a pink-white lining from each lid edge back
  into the eyeball, which closes the inner corner. The shader shades the top of the eye under the upper lid.
- **Speech shapes:** for the lips, V_Press, V_PressMax, V_Protrude, V_Pucker, V_Wide, V_Funnel, V_LowerLipIn, V_LowerLipDown
  and V_UpperLipUp; for the tongue, T_TipUp, T_Out, T_Back and T_Curl. The panel's "Mouth shapes for speech"
  buttons combine them with the jaw as M, P, B, AH, OO, EE, F, TH, T, S, K, CH, L and R. The shapes are phonetic:
  the tongue shows between the teeth only for TH, and behind the teeth for T and L.
- **Press (Andy's five-frame sheet, 12-15):** the Press slider runs V_Press from rest to tight over 0–75 (the red
  thins to a line and rolls in), then crosses into V_PressMax over 75–100 (frame 5: the lips bunch to the middle and
  push out, still sealed). The M, P and B mouth shapes use V_Press only.
- **Seam:** the delivered colour map has teeth painted inside the lips, which showed as white in the sealed seam.
  The build paints a smooth dark, matte line along the seam curve and darkens teeth-white texels on the inner lip.
- **Shading of moved lips:** the face is low-poly around the mouth, so the viewer welds UV-seam copies and smooths the
  change in normals over the mesh (8 passes) before applying it; without that, deformed lips shade as facets.
- **Comparison sheets:** `new_female/view_shots/v2_before_after.jpg`, `v2_mouth_shapes.jpg`, `v2_eyes.jpg` and
  `v2_press_frames.jpg`.
- **Lite copy:** `new_female/build_lite.py` writes `new_female_rigged_v2_lite.glb` from v2: the body-and-hair mesh
  goes from 691k to 150k triangles (meshoptimizer, which keeps original vertices and moves UV-seam vertices only along
  their seam), and the 4K textures become 2K. Face, eyes, mouth and all shapes are unchanged. Total 234k triangles
  against 775k. Open it with `bin/bust_view --glb new_female/new_female_rigged_v2_lite.glb`. Comparison: `v2_vs_lite.jpg`.

## Limits (the rig's, not the viewer's)

- **Lip sync:** v2 has mouth shapes, but nothing drives them from audio or text yet.
- **Eyeliner and lashes:** these are Meshy's texture and geometry, and v2 does not change them.
- **Surface colour:** the skin and hair are greyscale, as delivered.
- **Mouth interior:** the handoff calls it an approximation.
