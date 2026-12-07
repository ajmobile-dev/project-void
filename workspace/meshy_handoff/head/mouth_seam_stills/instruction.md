# BINDING HOTFIX SPECIFICATION: Mouth Seam Overshoot, Commissure Discoloration & Oral Cavity Depth

**Compliance Level:** **STRICT AND BINDING** (Normative terms **MUST**, **MUST NOT**, **REQUIRED**, **PROHIBITED** are mandatory. Silent departures, partial fixes, or unverified sign-offs are **PROHIBITED**.)  
**Primary Script Under Fix:** `/python/workspace/meshy_handoff/tools/build_head_avatar.py`  
**Shader Under Fix:** `/python/workspace/shaders/meshy_model.frag` (compiled to `meshy_model.frag.spv`)  
**Target Renderer:** `/python/workspace/vulkan_meshy_renderer.py` (single mesh, single primitive, single material, `MAX_MORPHS = 16`)  
**Visual Evidence Directory:** `/python/workspace/meshy_handoff/head/mouth_seam_stills/`  
**Source Recording:** `/python/Videos/Screencasts/Screencast_20261207_021556.webm` (`338×169`, `60 fps`, `22.85 s`)  
**Related Spec & Build Notes:** `/python/workspace/meshy_handoff/head/rendering-instructions.md`, `/python/workspace/meshy_handoff/head/BUILD-NOTES.md`  
**Toolchain:** Blender `5.2.4 LTS` (coordinates: `+Z` up, face toward `-Y`, character left `+X`, character right `-X`; scale: bust height `1.340` units ≈ `300 mm` $\Rightarrow$ **`1.0` Blender unit ≈ `224 mm`**, **`1 mm` ≈ `0.0045` units**, **`8–12 mm` ≈ `0.036–0.054` units**)

---

## 1. Mandatory Visual Evidence Index

Claude **MUST** inspect **`mouth_seam_contact_sheet.png`** and the individual frames in this directory before modifying any code, and **MUST** validate the rebuilt `avatar_core.glb` against every defect below:

| Still File | Timestamp | Confirmed Defect (All Must Be Eliminated) |
| :--- | :--- | :--- |
| `mouth_seam_contact_sheet.png` | `00:04.33 – 00:17.33` | 2×3 upscaled overview of Bugs 1, 2, and 3 across front, pursed, and 3/4 angles. |
| `01_00m04.33s_front_wide_left_overshoot.png` | `00:04.33` | **Bug 1 + Bug 3:** Cut extends ~10–11 mm past the viewer's left (character's right, `-X`) lip corner into cheek skin; flat beige teeth strip floats between lips. |
| `02_00m07.00s_front_both_corners_overshoot.png` | `00:07.00` | **Bug 1 + Bug 2:** Boxy cut overshoots *both* lip corners; pale blue/grey specular fringe outlines the cut perimeter. |
| `03_00m07.33s_front_pursed_slit_past_lips.png` | `00:07.33` | **Primary Repro (Bug 1 + Bug 2):** Lips pucker inward while the rigid horizontal slit slices straight across both cheeks with a bright grey/blue halo along the corners. |
| `04_00m08.33s_three_quarter_cheek_gash.png` | `00:08.33` | **Bug 1 + Bug 3:** Dark gash hooks past the oral commissure into the cheek plane; cavity lighting/depth breaks at 3/4 angle. |
| `05_00m11.00s_profile_corner_overshoot.png` | `00:11.00` | **Bug 1:** Seam slit extends behind the sculpted lip corner in deep 3/4 view. |
| `06_00m17.33s_front_open_left_overshoot.png` | `00:17.33` | **Bug 1 + Bug 3:** Wide dark cut slices into the viewer's left cheek skin; flat teeth polygon strip lacks recess/shadow. |
| `07_00m18.00s_front_mid_left_overshoot.png` | `00:18.00` | **Bug 1 + Bug 2:** Near-closed mouth still displays oversized left seam slit and prominent blue/grey/white specular halo framing the seam and cheek corners. |

---

## 2. Binding Hotfix Directives (Unified Meshy + Codebase Audit)

Every requirement in **Bug 1**, **Bug 2**, and **Bug 3** below is **MANDATORY**. Direct codebase root causes in `build_head_avatar.py` and `shaders/meshy_model.frag` have been audited and paired directly with Meshy's requirements.

---

### BUG 1 (CRITICAL): Mouth Cut Overshoots the Lip Corners into the Cheeks

* **Observed Problem:** The cut opening the lips extends horizontally 5–10+ mm past the anatomical oral commissures directly into the cheek skin. In wide, pursed, and 3/4 poses, black hollow slits carve into the cheeks.
* **Verified Codebase Root Causes (`build_head_avatar.py`):**
  1. **Hardcoded oversized & off-center `SEAM_CORNERS` (line 35):** `SEAM_CORNERS = ((-0.126, -0.012), (0.128, -0.021))` assumes a centered mouth at `x = 0`, whereas empirical color/depth profiling of `Meshy_AI_blue_streaked_hair_100k_retexture_20261207_texture.glb` proves the sculpted mouth is offset around **`x_mid ≈ +0.020`** with actual lip-to-cheek vermilion transitions near **`x ≈ -0.078` (character right / viewer left)** and **`x ≈ +0.115` (character left / viewer right)**. Setting `x = -0.126` slices **~0.048 units (~10.7 mm)** of pure cheek skin on the character's right (`-X`) and ~0.013 units (~3 mm) on the character's left (`+X`).
  2. **Zero horizontal taper on `lower_idx` in `jaw_weight()` (lines 441–446):** `lower_idx` receives flat weight `1.0` all the way to the vertex adjacent to the corner (`corner_idx = 0.5`, `upper_idx = 0.0`), producing a hard vertical cliff at the corners instead of a smooth anatomical hinge.
  3. **Off-center lip math (lines 470–596):** `lip_masks()`, `corner()`, `mouthFunnel`, and `mouthPucker` reference `p.x` relative to `0.0` (e.g., `-0.38 * p.x * L`) instead of `p.x - x_mid`, pulling pursed lips asymmetrically while leaving unattenuated slit corners open in the cheeks.

* **STRICT BINDING CORRECTIONS (ALL REQUIRED):**
  1. **Constrain the split strictly to the inner lip contact margin:**
     * Measure the true anatomical oral commissures (`x_comm_r` on `-X`, `x_comm_l` on `+X`) directly from the source mesh's sculpted lip geometry and base-color vermilion boundary—**DO NOT** assume symmetry around `x = 0.0`.
     * The split seam **MUST** terminate strictly **inside** the natural inward-tucking oral commissures (vermilion border to inner mucosa only).
     * Splitting **ANY** vertex on the outer facial cheek surface is **STRICTLY PROHIBITED**.
  2. **Weld lateral hinge corners:**
     * The extreme lateral left and right vertices of the upper and lower lip loops **MUST** remain **welded together** as single pivot corners (hinges) with **zero vertical split separation** and **zero upward Y/Z corner flare** (no "bat-wing" / horned corners).
  3. **Smooth zero-slope corner taper across `jawOpen` and all lip shapes:**
     * Normalize horizontal position $u \in [-1, 1]$ between the true welded commissures (`x_mid = 0.5 * (x_comm_r + x_comm_l)`, `half_w = 0.5 * (x_comm_l - x_comm_r)`).
     * Every lip separation displacement (including `jaw_weight` along `lower_idx` and `mouthFunnel` vertical separation) **MUST** taper smoothly to exact `0.0` at $u = \pm 1$ with zero slope at the hinges (e.g., $w(u) = \cos^2(\frac{\pi}{2} u)$ for $|u| < 1$, `0.0` outside)—eliminating the hard `1.0 -> 0.5 -> 0.0` cliff at the corners while preserving smooth ellipsoidal chin/mandible drop on `jawOpen`.
     * All symmetric lip morphs (`mouthPucker`, `mouthFunnel`, `mouthSmile`, `mouthFrown`, `lip_masks`, `corner()`) **MUST** center on `x_mid` (`dx = p.x - x_mid`), not `x = 0.0`.
     * In `mouthPucker` and `mouthFunnel`, outer-third lip vertices **MUST** compress inward together with the inner rim and attenuate vertical opening near the corners so pursed poses form a compact central oval/circle with **zero overhanging side slits** (must pass directly against `03_00m07.33s_front_pursed_slit_past_lips.png`).

---

### BUG 2 (CRITICAL): Severe Discoloration / Specular Halo Along the Mouth Seam

* **Observed Problem:** When the mouth is closed or near-closed, a prominent **blue/grey/white discolored fringe** and unnatural metallic/plastic specular reflection frame the mouth seam and cheek corners.
* **Verified Codebase Root Causes (`build_head_avatar.py` + `shaders/meshy_model.frag`):**
  1. **Normal seam disruption across the 90° lip-to-cavity fold (`build_head_avatar.py:295–301`):** `extrude_ring()` attaches perpendicular inner-lip cavity faces (`faces1`, facing `±Z`) directly onto the exterior seam vertices (`upper`, `lower`, `corners`), sets `f.smooth = True`, and calls `bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])`. Smooth-shading across that 90° crease tilts the exterior split-edge normals sideways/upward (`dot(N, V) -> 0`).
  2. **Unconditional blue-white rim light on grazing normals (`shaders/meshy_model.frag:76–77`):** `c += rim * vec3(0.45, 0.65, 0.95) * 0.55;` blasts both the tilted seam normals and the grazing inner cavity walls with bright icy-blue light—directly creating the blue/grey/white halo seen in `02`, `03`, and `07`.
  3. **UV bleed / strip boundary contamination (`build_head_avatar.py:110–175, 297–300`):** Exterior lip border vertices share geometry with extruded cavity faces mapped to the bottom 64 px strip (`v in [0, STRIP_V)`), and bilinear/mipmap filtering across the `v = STRIP_V` seam or stretched cavity-border UVs contaminates outer lip pixels with dark/desaturated strip colors.
  4. **Ignored AO channel (`build_head_avatar.py:151–152` + `shaders/meshy_model.frag:62–79`):** `mr_strip()` writes `AO = 1.0` (`R = 1.0`) for the entire cavity, and `meshy_model.frag` never reads `mr.r` at all—allowing full direct specular, ambient, and blue rim light inside the mouth seam and cavity.

* **STRICT BINDING CORRECTIONS (ALL REQUIRED):**
  1. **Strict UV isolation (Zero UV Bleed):**
     * Exterior lip and skin faces **MUST** strictly retain their original warm brown skin / lip gloss UV coordinates from the source mesh—**ZERO** stretching, remapping, or strip bleed onto any exterior face.
     * Add safe guard-band padding (at least `8 px` at 4096) between the original atlas bottom (`v = STRIP_V`) and the cavity/teeth strip regions, and clamp original face V coordinates slightly above `STRIP_V` so mipmaps/anisotropic filtering **NEVER** sample across the strip boundary.
     * Newly created interior oral cavity and gum faces **MUST** map exclusively to a dedicated **dark reddish-pink interior mucosa** UV region (`base_strip`) tapering smoothly into near-black in the deep throat pocket, with **matte roughness (`G >= 0.90`)** and **zero metallic (`B = 0.0`)** so the interior never produces plastic/metallic specular highlights.
  2. **Re-average & lock rest-pose (`Basis`) split-edge normals (Zero Seam Artifact):**
     * **Before** calling `bmesh.ops.split_edges()` and `extrude_ring()`, record the exact smooth outward vertex normals of the intact pre-cut neutral mesh for every vertex on and adjacent to the seam (`chain`).
     * After splitting and extruding the interior cavity wall, **MUST NOT** allow the perpendicular interior cavity faces (`faces1`) to bend or corrupt the exterior lip normals. Mark the interior fold edge sharp (or decouple cavity loop normals from exterior lip loop normals) and explicitly write the saved pre-cut continuous outward normals onto all exterior upper-lip, lower-lip, and commissure face loops using Blender `5.2.4` custom split normals (`me.normals_split_custom_set(...)`).
     * **Binding Invariant:** In `Basis` (neutral closed rest), every coincident upper/lower exterior lip seam vertex pair **MUST** have identical outward normal vectors (`dot(n_upper, n_lower) >= 0.9999`), matching the original uncut face mesh with **zero normal crease and zero specular seam**.
  3. **Strict Exterior Color Standard:**
     * The exterior lips and surrounding perioral skin **MUST** match the exact warm brown skin undertone and diffuse lip color values of the base model.
     * **ZERO** unshaded, desaturated, grey, white, or blue-tinted vertices or halo fringes may exist anywhere along the outer lip perimeter or cheek corners in closed or open poses.
  4. **Enforce AO attenuation on interior lighting & blue rim light (`shaders/meshy_model.frag`):**
     * Empirically verified: both `cyborg_avatar_rigged.glb` and `avatar_core.glb` have `mr.r == 255` (`1.0`) across 100% of their exterior surfaces.
     * In `shaders/meshy_model.frag`, read `float ao = mr.r;` from `metallicRoughnessMap` and multiply the cavity's direct lighting, rim light (`rim * vec3(0.45, 0.65, 0.95) * 0.55`), and ambient term by `ao` (or damp rim + direct lighting cleanly via `ao`). Recompile `shaders/meshy_model.frag.spv` with `glslc`.
     * Confirm zero visual change on `cyborg_avatar_rigged.glb` (since its `mr.r == 1.0` everywhere).

---

### BUG 3 (CRITICAL): Upper Teeth Geometry & Cavity Depth

* **Observed Problem:** The upper teeth render as a flat, overly bright beige polygon strip floating shallowly between the lips without anatomical curvature or shadow depth, and the cavity behind them is a disconnected sheet that leaks lighting/vertical shading artifacts.
* **Verified Codebase Root Causes (`build_head_avatar.py:295–363`):**
  1. Teeth sit only `y = seam_y + 0.028` (~6.3 mm) behind the seam, extend *below* the lip line (`zc - 0.010`), have flat uniform color `(0.86, 0.84, 0.78)` with low roughness `0.30` and `ao = 1.0` (catching full key light as a glowing beige strip).
  2. `extrude_ring()` stops at `depth = 0.030`, leaving a **gap** before the floating `wall_faces` sheet rather than forming a closed oral pocket; `mr_strip()` sets `AO = 1.0` across the cavity.

* **STRICT BINDING CORRECTIONS (ALL REQUIRED):**
  1. **Recess the upper teeth arch 8–12 mm backward behind the upper lip plane:**
     * Position the front face of the upper teeth arch at least **`8–12 mm`** (`+0.036` to `+0.054` Blender `+Y` units) behind the inner upper-lip plane, curving further backward (`+Y`) toward the sides like a real dental horseshoe arch.
     * Width of the teeth arch **MUST** stay strictly narrower than the clamped commissure span so teeth **NEVER** clip through the cheeks or corners at 3/4 angles (`04`, `05`).
     * Shade the teeth with subtle vertical/depth AO darkening (darker near the gumline and lateral premolars, lower diffuse brightness/specular under the upper lip) and position their incisal edge so they are **naturally shadowed/hidden when the mouth is closed or in resting conversation**, becoming subtly visible only on open vowels/smiles—never a flat floating beige ribbon.
     * Teeth **MUST** remain skinned 100% to `Head` and untouched by mouth morphs (`delta == 0`).
  2. **Build a closed, deep, light-absorbing oral pocket (`cavity AO = 0.0`):**
     * Extrude the inner lip mucosa smoothly inward (`-Y` -> `+Y`) with subtle inward lip roll (3D lip thickness, not a paper-thin edge) and connect it **continuously** into a closed, recessed oral pocket extending deep behind the teeth arch (clamped safely behind the face surface via `behind_face()` so it never pokes through the cheeks or chin at any pose).
     * Map the deep oral pocket to **`cavity AO = 0.0`** in `mr_strip` (`R = 0.0` in the deep cavity, transitioning smoothly up to `~0.15–0.25` only on the inner wet-line mucosa, with high roughness `G >= 0.90`, `B = 0.0`), paired with the `shaders/meshy_model.frag` `ao` multiplier so open vowels reveal a **true, light-absorbing dark mouth interior** with zero background light clipping, zero blue rim glow, and zero vertical shading stripes.

---

## 3. Non-Negotiable Architecture & Renderer Constraints

1. **Single Mesh / Single Primitive / Single Material:** Exported `avatar_core.glb` **MUST** remain one mesh node, one primitive (`primitives[0]`), and one PBR material (`vulkan_meshy_renderer.py` drops additional primitives/materials).
2. **Exact Joint & Morph Contract:** Preserve all 4 skin joints (`Root_Anchor`, `Neck`, `Head`, `Hair_Bangs`) and all 16 morph targets in the exact order and exact names defined in `rendering-instructions.md` Section 3 (`jawOpen`, `mouthFunnel`, `mouthPucker`, `mouthSmile`, `mouthFrown`, `mouthClose`, `mouthUpperUp`, `eyeBlinkLeft`, `eyeBlinkRight`, `eyeSquint`, `eyeWide`, `browInnerUp`, `browDown`, `cheekSquintLeft`, `cheekSquintRight`, `hairBangsSway`).
3. **Preserve Lip-Sync Invariants (`meshy_visemes.py` / `BUILD-NOTES.md`):** Keep `mouthClose` compatible with ARKit minus-jaw semantics (`mouthClose <= jawOpen`), `jawOpen` safe up to `1.0` in the GLB (runtime conversational cap `0.55`), and zero regression on eyes, cyan iris emissive glow, blinks, brows, cheeks, or `hairBangsSway`.
4. **Preserve Cyborg Compatibility:** Any shader change in `shaders/meshy_model.frag` **MUST** leave `cyborg_avatar_rigged.glb` visually identical.

---

## 4. Mandatory Pass/Fail Acceptance Gate (No Sign-Off Without Proof)

Claude **MUST NOT** declare this hotfix complete until `avatar_core.glb` is rebuilt, rendered **through the actual Vulkan renderer (`vulkan_meshy_renderer.py`)** as well as the pose contact sheet (`render_poses.py`), and **EVERY SINGLE GATE BELOW PASSES**:

| Gate | Pose & Camera Angle | Mandatory Pass Criteria (Zero Exceptions) |
| :--- | :--- | :--- |
| **G1 — Neutral Rest** | `Basis` (Front + 3/4 `±35°`, close-up on mouth) | **ZERO** visible cut line past either lip corner. **ZERO** blue, grey, or white specular halo along the closed lip seam or cheek corners. Exterior lip/skin color and normal shading match the uncut source mesh seamlessly. |
| **G2 — Wide Open** | `jawOpen = 0.55` & `1.0` (Front) | Smooth anatomical oval opening strictly bounded inside the welded oral commissures. Chin/jawline drops naturally. **ZERO** cheek gash on either side (verify against `01`, `02`, `06`). Deep dark light-absorbing cavity interior (`AO = 0.0`, zero blue rim glow, zero vertical stripes). |
| **G3 — Pursed / Funnel** | `mouthPucker = 0.9, jawOpen = 0.2` & `mouthFunnel = 0.9, jawOpen = 0.4` (Front) | Compact central rounded opening centered on the lips; lateral corners sealed smoothly with **ZERO** horizontal slit slicing into either cheek (verify against `03`). |
| **G4 — 3/4 & Deep 3/4 Open** | `yaw = ±35°` and `±55°`, `jawOpen = 0.8` | Lip corners hinge cleanly at the anatomical commissures with **ZERO** dark hook extending into the cheek, **ZERO** cavity poke-through, and **ZERO** exposed side edge of the teeth arch (verify against `04`, `05`). |
| **G5 — Bilabial Seal** | `mouthClose = 1.0` (with `jawOpen = 0.0` and `0.5`) (Front + 3/4) | Clean full lip contact seal with **ZERO** dark side crack, **ZERO** cheek slit, and **ZERO** discolored specular halo (verify against `07`). |
| **G6 — Recessed Teeth Check** | Neutral, `jawOpen = 0.35`, `jawOpen = 0.85`, `mouthSmile = 0.8` | Upper teeth arch is clearly recessed `8–12 mm` (`0.036–0.054` units) behind the upper lip plane, curved in 3D, shadowed in rest/low speech, and never appears as a flat bright beige polygon strip floating between the lips. |
| **G7 — Regression & Performance** | Live Vulkan render (`avatar_core.glb` & `cyborg_avatar_rigged.glb`) | Locked **≥ 30 FPS** on Quadro M600M (`< 33 ms/frame`), 0 Vulkan validation/runtime errors, `cyborg_avatar_rigged.glb` visually unchanged, and `avatar_core.glb` morph/bone counts intact (`16` morphs, `4` joints). |

---

## 5. Verbatim Meshy Hotfix Reference (Canonical Source)

> **# Urgent Mesh & Texture Hotfix: Mouth Seam Overshoot & Commissure Discoloration**
>
> Claude, review the screengrab stills from `Mouth Seam Overshoot Stills — Screencast_20261207_021556.webm`. Three critical visual bugs must be corrected in the mouth build script:
>
> * **Bug 1 — Mouth Cut Overshoots the Lip Corners into the Cheeks:** Constrain the lip seam slit strictly between the natural inward-tucking mouth corners (the oral commissures). The extreme lateral left and right vertices of the upper and lower lip loops must remain **welded together** as pivot corners (hinges). Only the inner lip contact margin (vermilion border to inner mucosa) should split; **do not cut into the outer facial cheek surface.**
> * **Bug 2 — Severe Discoloration / Specular Halo Along the Mouth Seam:**
>   1. **UV Bleed / Misaligned UVs:** Map newly created interior oral cavity and gums to a dedicated dark reddish-pink interior mucosa color/UV region; exterior lip vertices must strictly retain their original warm brown skin / lip gloss UV coordinates.
>   2. **Normal Map Seam Inversion:** Re-average and weld split-edge vertex normals in the closed rest pose so that in `Basis` (neutral rest), the normal vectors on the upper and lower lip margins point continuously outward with zero seam artifact.
>   3. **Strict Color Standard:** Lips and surrounding skin must match the exact warm undertone and diffuse color values of the base model. No unshaded or default grey/blue vertices may exist on the outer lip perimeter.
> * **Bug 3 — Upper Teeth Geometry & Cavity Depth:**
>   1. Recess the upper teeth arch at least 8–12 mm backward into the mouth cavity behind the upper lip plane so they are shadowed naturally when the mouth is closed or in resting conversation.
>   2. Extrude the cavity backward to form a dark, light-absorbing oral pocket (cavity AO = 0.0) so open vowels reveal a natural dark mouth interior rather than clipping background light.
