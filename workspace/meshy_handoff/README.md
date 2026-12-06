# Meshy handoff: pulled, fixed, and rigged

Source: https://www.meshy.ai/agent/shared/shr_a0fe5aae3e84ddf183a9a7ae (Meshy 3D Agent, "Real-Time TTS-Driven Android in Vulkan"). Pulled, fixed and rigged 2026-12-05/06 by Sandra. Lip-sync bug fixes (`/python/bug-fixes.md` Phases A and B) are implemented in `workspace/meshy_visemes.py`; Phase C results are in `workspace/lipsync_qa/results_phaseA.txt` and `results_phaseB.txt`; before/after pose sheets are `rigged/poses_phaseA/contact_sheet.png` and `rigged/poses/contact_sheet.png`.

| Path | What it is |
| :--- | :--- |
| `rigged/cyborg_avatar_rigged.glb` | **The asset to load.** Skinned, 16 morph targets, upper teeth, emissive map |
| `rigged/cyborg_avatar_rigged.blend` | Same scene for hand editing in Blender (textures beside it) |
| `rigged/poses/contact_sheet.png` | Renders of every pose, made from the re-imported GLB |
| `avatar.vert`, `avatar.frag` | Shaders, **fixed** (see below) |
| `AvatarAnimationController.hpp` | TTS viseme and blink controller, **fixed** |
| `SkeletalState.hpp` | Head and neck pose, **fixed** |
| `tools/` | Scripts that rebuild everything (see "Rebuilding") and the C++ test |
| `SYSTEM_ARCHITECTURE_VULKAN_AVATAR.md` | Meshy's final handoff text (fences repaired, text unchanged) |
| `FIRST_DRAFT_HANDOFF.md` | Meshy's earlier draft, archival only; its shader does not compile |
| `Meshy_AI_cyborg_android_bust_20261206/` | Meshy's source files: original dense OBJ and the 10k quad remesh |

## The rigged asset

`rigged/cyborg_avatar_rigged.glb`, built from Meshy's 10k quad remesh:

| Item | Value |
| :--- | :--- |
| Geometry | 1 primitive, 16,567 vertices, 20,114 triangles, **16-bit indices** (`VK_INDEX_TYPE_UINT16`) |
| Attributes | `POSITION`, `NORMAL`, `TEXCOORD_0`, `JOINTS_0`, `WEIGHTS_0` (no tangents: the shader derives them) |
| Skin joints (index order) | 0 `Chest_Anchor`, 1 `Neck`, 2 `Head`. Same order as `SkeletalState` |
| Morph targets (GLB order) | 0 `jawOpen`, 1 `mouthClose`, 2 `eyeBlinkLeft`, 3 `eyeBlinkRight`, then the Phase B shapes 4 `mouthFunnel`, 5 `mouthPucker`, 6–7 `mouthSmileLeft/Right`, 8–9 `mouthStretchLeft/Right`, 10 `mouthRollLower`, 11–12 `mouthUpperUpLeft/Right`, 13–14 `mouthPressLeft/Right`, 15 `mouthShrugLower`. Position **and** normal deltas. Default weights 0. 16 is the renderer's limit |
| Material | Base color, metallic-roughness, normal, **emissive** (`emissiveFactor` 1,1,1), double-sided |
| Axes | glTF standard: +Y up, face looks toward +Z, origin at the bust's centre |

What was done to Meshy's mesh (`tools/build_rigged_avatar.py`):

* **Mouth:** the lip crease (a single edge chain between the mouth corners) is cut open. A two-ring cavity is built behind it, closed at the back, and textured from a small dark patch painted into an unused corner of the atlas (UV 0.023, 0.023). At rest the lips still meet, so the neutral face is unchanged.
* **`jawOpen`:** rotates the lower lip, chin and lower cheeks 14° about a hinge in front of the ear. The weight falls off softly across the cheeks and is sharp at the lip line.
* **`mouthClose`:** ARKit meaning, which is *lips together while the jaw is open*. It cancels `jawOpen`'s movement of the lower lip only, so it must not exceed `jawOpen`; the controller respects this.
* **Blinks:** the eyes have no lids, so each blink is a "shutter" that squashes the glowing eye shut vertically. ARKit Left is the character's left (the viewer's right).
* **Skin weights:** the chest and shoulders follow `Chest_Anchor`. The cables blend from `Chest_Anchor` through `Neck` to `Head`. The skull, face, ears and jaw follow `Head`.
* **Emissive map:** made from the cyan pixels of the base color (`tools/make_emissive.py`). It lights the eyes, the ear rings and the neck accents.

* **Phase B mouth shapes** (bug-fixes.md 6B): the 12 shapes above, built from smooth masks around the lip crease. Character left is +X. The original four targets are unchanged.
* **Upper teeth and shaded cavity** (6B.8): an ivory upper-teeth strip 14 mm behind the lip seam, skinned to `Head` and never morphed, hidden while the lips are closed. The cavity runs from warm dark red at the lips to near-black at the back. Both use painted patches in an unused atlas corner.

Size check for this GPU (Quadro M600M, 2 GB): 16 targets × 16,567 vertices × 32 B ≈ 8.5 MB of morph deltas.

### Loading it into the shaders

| Shader input | Fill from |
| :--- | :--- |
| Vertex buffer locations 0–4 | `POSITION`, `NORMAL`, `TEXCOORD_0`, `JOINTS_0` (convert to `uvec4`), `WEIGHTS_0` |
| `SkeletonUBO.joints[0..2]` | `SkeletalState::jointMatrices`. Load `localRest` from the joint nodes' TRS and `inverseBind` from `skins[0].inverseBindMatrices`. Fill slots 3–7 with identity |
| `MorphUBO` | `vertexCount = 16541`, `targetCount = 4`, weights from `packGpuWeights(buildTargetRemap(targetNames), out)` |
| `MorphStorage` | For each target t and vertex v: `deltas[(t*16541+v)*2]` = position delta, `+1` = normal delta. Sparse accessors must be expanded to dense |
| Textures (set 1) | Base color and emissive `_SRGB`; metallic-roughness and normal `_UNORM` |
| `MaterialUBO` | `baseColorFactor` 1, `metallicFactor` 1, `roughnessFactor` 1, `normalScale` 1, `emissiveFactor` 1 (raise above 1 for bloom) |

## Fixes made to Meshy's code

`avatar.frag`
1. Metallic and roughness were swapped. Now roughness = G and metallic = B, per glTF.
2. Base color was gamma-decoded twice if uploaded as sRGB. Now the texture must be `_SRGB`, and the shader does no `pow(2.2)`.
3. glTF material factors were ignored. Added `MaterialUBO` at set 1, binding 4.
4. The hard-coded `* 2.5` emissive boost is replaced by `emissiveFactor`.
5. Back faces of the double-sided material were lit with the wrong normal. The normal is now flipped when `!gl_FrontFacing`.
6. Roughness is clamped to at least 0.04.
7. Output gamma is kept, so the swapchain must be UNORM (as in `vulkan_window.py`).

`avatar.vert`
1. `float weights[64]` in a std140 UBO has a 16-byte stride per element, so a packed C++ `float[64]` would be read wrong. Now `vec4 weights[16]`, with weight *i* at `[i/4][i%4]`.
2. The loop count was hard-coded to 52. It now uses `morph.targetCount`, capped at 64.
3. Normal deltas were ignored. They are now applied, interleaved with the position deltas.
4. The per-vertex `transpose(inverse(mat3))` is replaced by `mat3(skinMatrix)`, which is correct for rotation-plus-translation joints.
5. Documented how to feed an unskinned mesh.

`AvatarAnimationController.hpp`
1. `mouthClose` was never reset, so the lips stayed shut after the first M, B or P.
2. M/B/P set `mouthClose = 1` with the jaw shut. Under ARKit meaning that pushes the lower lip through the upper lip. Now M/B/P sets `jawOpen = mouthClose = 0.12`, which gives pressed lips.
3. The `ARKit` enum had 12 invented indices. It now has all 52 real names in Apple's order, plus `ARKit::indexOf(name)`.
4. Added `buildTargetRemap()` and `packGpuWeights()` to map ARKit weights to the GLB's morph target order.
5. `rand()` is replaced with a seeded `std::mt19937`, and missing includes are added.

`SkeletalState.hpp`
1. Joint matrices lacked inverse bind matrices, so a skinned mesh would jump away from its bind pose. Now `model * globalJoint * inverseBind`.
2. Rest offsets and inverse binds are data (`localRest`, `inverseBind`), to be loaded from the GLB.
3. The rotation split is `neckShare = 0.4`, matching section 3.2 of the handoff.
4. It outputs all 8 matrices the shader expects. Added `model` and `idleScale`.

## Verification

* **Shaders:** `glslc -Werror` compiles both.
* **C++ test:** `tools/test_handoff.cpp` (g++ 16, `-Wall -Wextra -Werror`) passes. It checks the following:
  * Visemes, including that M/B/P keeps `mouthClose == jawOpen` and that `mouthClose` releases afterwards.
  * Blinks fire and reopen.
  * ARKit name lookup and remap work.
  * The bind pose gives identity skinning matrices.
  * Neck pivot, chest anchor and model matrix behave correctly.
* **GLB structure:** `tools/inspect_glb.py` confirms the joints, the 4 targets with normals, default weights of 0, skin weights summing to 1, and the emissive material.
* **Round trip:** the GLB was re-imported into an empty Blender scene and 13 poses were rendered (`rigged/poses/`): jaw at 50% and 100%, jaw with `mouthClose`, each blink, nod, turn, tilt, and nod with jaw.
* **Not yet tested:** a real Vulkan pipeline. No engine loads the GLB yet.

## Known limitations

* The open mouth's outline is angular, because the remesh has only a few edges along the lips.
* The character's right-eye blink leaves a small fold just below the eye.
* 16 of the 52 ARKit shapes exist (all mouth shapes the lip-sync recipes use). Brows, cheeks and frowns would need sculpting; the renderer logs once and ignores names the GLB lacks.
* Smile and stretch are subtle on this low-poly mouth: the lips have few edges to move.
* The emissive map also lights the ear rings and neck accents, so a blink does not dim them (blinks are geometric, not a glow dimmer).
* The blocky patches on the lips and cheeks come from Meshy's texture bake.
* Blender here logs an OpenColorIO mismatch: system OpenColorIO 2.4.2 cannot read Blender 5.2's 2.5 config. Renders and texture saving worked, and the base color was checked (mean value ≈ 128 of 255, dark mouth patch present), but colour management may be off in other uses.

## Rebuilding

From this folder:

```bash
python tools/make_emissive.py Meshy_AI_cyborg_android_bust_20261206/Meshy_AI_cyborg_bust_10k_remesh_20261206_texture_remesh_quad.glb rigged
```

```bash
blender -b --factory-startup --python tools/build_rigged_avatar.py -- Meshy_AI_cyborg_android_bust_20261206/Meshy_AI_cyborg_bust_10k_remesh_20261206_texture_remesh_quad.blend rigged/emissive.png rigged
```

```bash
blender -b --factory-startup --python tools/render_poses.py -- rigged/cyborg_avatar_rigged.glb rigged/poses && python tools/render_poses.py --sheet rigged/poses
```

```bash
python tools/inspect_glb.py rigged/cyborg_avatar_rigged.glb
```

The build script asserts the landmark positions it was tuned for, so a different mesh fails loudly instead of rigging badly.

## Remaining notes on Meshy's handoff text

* The glTF JSON in section 4 has `//` comments and `...`, so it is illustrative, not valid JSON.
* Section 9's `glslangValidator` is not installed here; `glslc` does the same job.
