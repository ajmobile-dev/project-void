# Human head avatar: what was built from `rendering-instructions.md`

Built 2026-12-07 by Sandra. Output: `rigged/avatar_core.glb` (plus `avatar_core.blend`, `textures/`, `poses/contact_sheet.png`).

Run it in the app:

```bash
/python/.venv/bin/python /python/workspace/vulkan_window.py --model /python/workspace/meshy_handoff/head/rigged/avatar_core.glb
```

Without `--model` the app still shows the cyborg (`cyborg_avatar_rigged.glb`), as Gemini's requirements doc pins.

## Rebuild

From `/python/workspace/meshy_handoff`:

```bash
python tools/make_head_maps.py head/Meshy_AI_blue_streaked_hair_100k_retexture_20261207_texture.glb head/rigged
```

```bash
blender -b --factory-startup --python tools/build_head_avatar.py -- head/Meshy_AI_blue_streaked_hair_100k_retexture_20261207_texture.blend head/rigged
```

```bash
blender -b --factory-startup --python tools/render_poses.py -- head/rigged/avatar_core.glb head/rigged/poses && python tools/render_poses.py --sheet head/rigged/poses
```

## The asset

| Item | Value |
| :--- | :--- |
| Mesh | One mesh, one primitive, one material. 34,058 vertices / 53,806 triangles after the cut (GLB splits UV seams) |
| Base | Bisected flat at z = −0.34 (Blender), capped, cap coloured from the neck skin (2.1) |
| Skin (joint order) | `Root_Anchor`, `Neck`, `Head`, `Hair_Bangs` |
| Morph targets (order of Section 3) | `jawOpen`, `mouthFunnel`, `mouthPucker`, `mouthSmile`, `mouthFrown`, `mouthClose`, `mouthUpperUp`, `eyeBlinkLeft`, `eyeBlinkRight`, `eyeSquint`, `eyeWide`, `browInnerUp`, `browDown`, `cheekSquintLeft`, `cheekSquintRight`, `hairBangsSway` |
| Mouth | Lip seam found by shortest path along the groove, split open; inner-lip wall, curved dark back wall behind the lips (kept 2 cm behind the face surface), upper teeth strip. Lip side decided by geodesic distance from the seam |
| Eyes | Cyan iris glow (`#00C8FF`) in the emissive map, emissive strength 3 (`KHR_materials_emissive_strength`) |
| Material extras | `avatar_skin_sss: 0.35`, read by the renderer for the skin wrap-diffuse |
| Textures | Base color and normal 4096, metallic-roughness and emissive 2048. Each has a strip added at the bottom (64 px at 4096) for the cavity and teeth colours, because the atlas had no free space; all original UVs were rescaled into the upper part |

## Where this differs from the instructions (agreed before building)

* **No `Eye_L` / `Eye_R` bones.** The eyes are painted on a fused surface with no eyeballs. Texture-space gaze was tried and dropped: the UV atlas splits each eye into many small islands.
* **Blinks, squint, wide, brows and cheeks are shape keys**, built from the measured eye centres (`rigged/eyes.json`).
* **Viseme engine (4.2) not ported.** The existing solver (`meshy_visemes.py`) keeps the bug-fixes.md rules and uses this head's shape names with the Section 4.1 lip values (`RECIPE_SET = "doc"`, chosen automatically from the GLB's morph names). jawOpen stays capped at 0.55; M/B/P seal with jaw 0 / mouthClose 0; `mouthClose ≤ jawOpen`.
* **Skin shader (5.2) not dropped in.** Its wrap diffuse with warm scattering was added to `shaders/meshy_model.frag`, scaled by the material's `avatar_skin_sss` (0 for the cyborg, which renders as before).
* **No BC7 / BC5.** No encoder is installed; the uncompressed textures fit the 2 GB card.
* **The mesh is triangles, not quads.** The instructions describe quad flow; the GLB is 99,772 triangles.

## Renderer upgrades (instructions 6), now in `vulkan_meshy_renderer.py`

4× MSAA resolved on the GPU before readback, 16× anisotropic filtering, per-channel texture limits, vertex / index / morph buffers in device-local memory, `KHR_materials_emissive_strength`, skin SSS amount. Measured on the Quadro M600M: about 8–10 ms per frame for both models.

## Verified

* 24-pose contact sheet from the re-imported GLB (`rigged/poses/contact_sheet.png`).
* Live run with scarlett.wav: 31 fps, jawOpen max 0.54, all 7 M/B/P held ≥ 3 frames, mouthClose never above jawOpen, idle 0.001.

## Known limitations

* Slight skin crease at the right lip corner when the jaw is fully open.
* A thin sliver at the tip of the bangs strand at full `hairBangsSway`.
* The cavity walls show faint vertical shading lines when wide open.

## Mouth hotfix (2026-12-07, `mouth_seam_stills/instruction.md`)

* **Bug 1, overshoot:** the commissures are now measured from the seam groove (vertices recessed behind their neighbours), stopping one vertex inside its end: x = −0.074 (char. right) and +0.120 (char. left), mouth centre +0.023 (the spec's estimate was −0.078 / +0.115). Only those 20 seam vertices are split; the corners stay welded. Lip separation (jaw, funnel, upper lip, cavity) tapers as cos² to zero at the corners; the jaw-weight method blends into the outer-jaw weight across a band (removed a cheek dent). All lip shapes are centred on the measured mouth middle; pucker draws the outer third in harder.
* **Bug 2, discolouration:** 16 px guard band (atlas bottom row repeated) between the atlas and the strip; original UVs keep their texels exactly (only rescaled to make room). The intact face's normals are saved before the cut and written back as custom split normals on every exterior loop around the mouth (seam pairs: min dot = 1.000000). `meshy_model.frag` reads AO (`mr.r`) and applies it to direct, rim and ambient light; skin (`avatar_skin_sss > 0`) gets no blue rim.
* **Bug 3, teeth and depth:** teeth are a curved horseshoe arch 10 mm (0.045) behind the seam plus 0–5 mm toward the sides, 62 % of the commissure span, gumline darker and pink, edge ~2 mm below the lip line; hidden at rest, a shadowed sliver on wide openings. The mouth is a closed pocket (inner-lip ring with roll → deep ring → cap), kept behind the face surface; mucosa AO 0.22 → 0.0 deep, roughness 0.92, metallic 0.

Gates: `tools/mouth_gates.py` renders G1–G6 through the Vulkan renderer (`mouth_seam_stills/gates_after.png`). G5 uses the runtime clamp `mouthClose ≤ jawOpen`. G7: live 31.3 fps with voice, no errors; cyborg renders bit-identical to the pre-change reference (0 differing values, two poses); 16 morphs and 4 joints intact.

## Visual defect fix (2026-12-07, `visual_defect_audit/fix-immediately.md`)

Rebuilt from the Meshy source in three stages; the previous build is kept in `rigged/pre_defect_fix/`.

```bash
python tools/make_head_maps.py head/Meshy_AI_blue_streaked_hair_100k_retexture_20261207_texture.glb head/rigged
```

```bash
blender -b --factory-startup --python tools/build_head_avatar.py -- head/Meshy_AI_blue_streaked_hair_100k_retexture_20261207_texture.blend head/rigged
```

```bash
python tools/make_head_textures.py head/Meshy_AI_blue_streaked_hair_100k_retexture_20261207_texture.glb head/rigged
```

`tools/audit_views.py <glb> <out_dir>` renders the audit's 12 views and 6 macro crops through the Vulkan renderer.

| Defect | Fix |
| :--- | :--- |
| D1 boxy hair | Real MikkTSpace TANGENT in the GLB and the shader (no dFdx frame); 4096 x 4096 maps, no non-power-of-two rescale; normal map converted per texel into the new tangent frames, stored 16-bit and uploaded 16-bit; geometric specular AA; area x angle weighted normals |
| D2 ear tears | Mesh 2-manifold (holes, >2-face edges, bow-tie vertices repaired); ears re-unwrapped ANGLE_BASED; whole atlas repacked: every island has >= 38 px gutter per side (checked, 16 required), gutters filled with the nearest island colour; hair/skin patches on the ears repainted |
| D3 earrings | Studs and stray piercing flaps deleted on both lobes, lobes re-bridged with quad rings placed by biharmonic fairing; grey crust repainted |
| D4 bangs | Open strand tips closed; folded hooks (edges bending > 120 deg) Taubin-faired; skin shards inside hair repainted |
| D5 nape | Fine follicle stipple in an 8 mm band under the nape hairline |
| D6 nostrils / lids | Inner nostrils #1A0E0B; eye whites flat-normal, roughness 0.2; continuous pink-tan lower-lid wetline, roughness 0.10 along its centre |
| D7 iris | Soft limbal falloff on the glow, dark limbal ring |
| D8 lips | Texture now matches the source exactly; no self-intersections (BVH test 0 pairs, pocket rebuilt to enclose the teeth) |
| D9 sheen / collar | Skin roughness 0.56 (0.30 nose bridge, lip wetline, forehead centre), hair 0.72, metallic 0, skin F0 0.028; collar rounded (r 0.02) and capped dark neutral |

Pre-flight gate (fix-immediately.md Section 3) runs before export on the object `Avatar_Bust`: 0 non-manifold edges/vertices, 0 faces under 1e-7, no earring vertices left, one consistent winding. The texture stage reads the GLB's own UVs and refuses to run if the GLB and the build data differ.

Renderer: tangents, 16-bit maps, per-material `avatar_texture_max` and the skin path (F0, front-face normals, specular AA) are enabled only by this head's material extras; the cyborg renders bit-identical (checked on 3 poses).

Known residual (before the ear fix below): two tiny dark marks and a jagged edge on the back of the right ear's helix rim where it meets the hair (Meshy source texture), visible only in macro crops, under 1 px in the app window.

## Ear fix (2026-12-07, Meshy's ear-segmentation instructions; texture only)

Section "4b. ear roots by geometry" in `tools/make_head_textures.py`, both ears. Mesh, rig and morphs are byte-identical; only texels in each ear's zone change.

- The ear is found as geometry (`tools/ear_gates.py`): a robust quadric fit of the side of the head, then the connected surface standing more than 6 mm out of it, grown down to 2 mm within 2.5 mm. The ear itself is skin: hair-coloured texels and thin specks on it are repainted from ear skin.
- Root band (20 mm around the ear): hair versus skin is a same-surface Gaussian vote (sigma 3 mm), so chips and sawtooth disappear and the boundary stays where it was, only smooth. Hair is refilled along the strands (vertical distance counts 0.3x); a narrow band blends the two.
- Hairline notches: the Meshy bake painted a few small patches skin inside the hair at the hairline (a whole quad behind the lower right ear). An atlas white top-hat (luminance minus a grey opening, radius 8 px) finds skin patches brighter than all around them that touch hair; each is grown over the rest of the bright patch plus one texel and refilled from the 3 px ring around it, so the root shadow runs through. 8 patches right, 10 left.
- The hairline stipple keeps the hair pool it had before this pass, so nothing outside the ear zones moves.

Check, after a rebuild:

```bash
python tools/ear_gates.py head/rigged_v2/avatar_core.glb head/rigged/pre_ear_fix/avatar_core.glb head/rigged_v2/bake_data.npz /tmp/ear_gates
```

E2 (hair marks on the ear) 0 on both ears, E3 (texels changed outside the ear zones) 0 in all four maps, E4 (mesh/rig/morph bytes) identical: all pass. E1 (thin chips in the side and rear views, image morphology) fails its 10 % target at 48 % right and 60 % left of the original count; Andy checked both ears live at 4x zoom and accepted them. About 11,500 atlas gutter texels (padding, not rendered directly) change with their neighbours. The pre-fix model is kept in `head/rigged/pre_ear_fix/`.


## Stylesheets (2026-12-08)

A stylesheet recolours the finished maps per region; the mesh, UVs, rig, morphs and normal map are never touched. The texture stage (section 11) saves the regions next to the GLB in `style_regions.npz` (skin, painted hair, brows, lashes, lips, lower-lid wetline, nostrils, irises, sclera, mouth inside, teeth, collar, with soft weights where they blend into skin).

- `head/styles/default.json`: the current look, measured from the maps (`--record`), plus a digest of the mesh / rig / morph bytes. Applying it reproduces `rigged_v2/avatar_core.glb` byte for byte.
- `head/styles/skin-2.json`: Meshy's `skin-2.md` (roughness / metallic ranges) with colours sampled from Andy's concept image; built model in `head/styles/skin-2/avatar_core.glb`.
- A style refuses to run on a GLB whose geometry digest differs from `default.json`: re-record after any rebuild that changes the mesh.

From `/python/workspace/meshy_handoff`:

```bash
python tools/apply_style.py head/styles/skin-2.json head/rigged_v2 head/styles/skin-2
```

```bash
python /python/workspace/vulkan_window.py --model /python/workspace/meshy_handoff/head/styles/skin-2/avatar_core.glb
```

Known gaps in skin-2: brows only silver on their upper part (the brow window starts above the lid crease), the lashes are a few painted texels so their crystal tips barely show, no warm eyeshadow (the model's baked eye shading shows through).
