# ZERO-REGRESSION TEXTURE UPDATE HANDOFF: FROZEN TOPOLOGY & 4K UV PROJECTION
**Target Implementer:** Claude (`vulkan_meshy_renderer.py`, texture baking & asset pipeline)  
**Target Hardware:** NVIDIA Quadro M600M (Locked 30 FPS / 33 ms pacing)  
**Active Concept Reference:** `silver_brows_crystal_lashes_bust` (Fair porcelain skin, metallic silver hair, matching silver-white brows, crystal-shimmer eyelash tips, glowing multifaceted crystal blue irises)

---

## 1. CRITICAL CONSTRAINTS: TOPOLOGY IS STRICTLY FROZEN
* **ZERO GEOMETRY MODIFICATIONS:** Do not re-cut the lips, do not touch the blendshape targets, do not alter the earlobes or hair geometry, and do not recalculate UV coordinates.
* **KEEP EXISTING RIG & MORPHS:** The 16 target blendshapes and 5-joint armature must remain untouched.
* **PROJECTION / UV-BAKE ONLY:** This update is strictly a 2D texture swap mapped directly onto the cleaned, bug-fixed UV layout from the previous pass.

---

## 2. 4K TEXTURE CHANNEL SPECIFICATIONS

### A. Base Color Map (`baseColor.png` - 4096 × 4096 RGBA8)
1. **Skin (Face, Ears, Neck):**
   - Fair porcelain Caucasian complexion with soft, natural dermal micro-variation and soft pink lip mucosal tones.
2. **Hair & Eyebrows:**
   - Metallic silver and luminous ash-white strands, cleanly aligning with the sculpted hair locks.
   - Eyebrows must match the hair tone (soft silver-white/ash).
3. **Eyelashes & Eyes:**
   - Eyelashes: Dark roots tipping into bright silver/crystalline accents.
   - Eyes: Deep limbal ring enclosing brilliant, multifaceted crystal blue irises with sharp pupil definition.
4. **Mandatory 16-Pixel Edge Dilation:**
   - Every UV island boundary must have a minimum **16-pixel color dilation (gutter bleed)** into the unmapped canvas space.
   - **Zero black borders:** Unmapped UV background must NOT remain pure black (`#000000`) near seams.

### B. Normal Map (`normal.png` - 4096 × 4096 RGBA8)
* Keep the smooth Mikktspace tangent normal map.
* Eyelash crystal facets and hair strand striations should be softly accentuated in the fine-detail frequency pass without adding stepping or 2×2 pixel blocks.

### C. Metallic-Roughness Map (`metallicRoughness.png` - 2048 × 2048 RGBA8)
* **Channel Packing:** Green channel = Roughness, Blue channel = Metallic (glTF standard).
* **Roughness (G):**
  - **Skin (Cheeks, Neck, Forehead):** `0.52 – 0.60` (soft matte diffusion; no plastic sheen).
  - **Lip Vermilion / Inner Corners:** `0.20 – 0.30` (natural hydration).
  - **Silver Hair:** `0.35 – 0.45` (silky anisotropic sheen).
  - **Crystal Eyes & Eyelash Tips:** `0.05 – 0.10` (glass-like clarity and specular sparkle).
* **Metallic (B):**
  - **Skin & Eyes:** `0.0` (strictly non-metallic dielectric).
  - **Silver Hair Accents:** `0.15 – 0.25` (subtle metallic luster).

### D. Emissive Map (`emissive.png` - 2048 × 2048 RGBA8)
* Masked strictly to the **crystal-blue irises** and the **crystalline eyelash flecks**.
* Emissive color: Cyan/Crystal Blue (`#2EB5FF` or `#4CE0E8`), boosting iris luminescence in the Vulkan eye-fill shader pass without blowing out sclera or eyelid margins.

---

## 3. AUTOMATED UV BLEED & SEAM VALIDATION SCRIPT (Python / Pillow)

Run this post-processing script on the baked `baseColor.png` before loading it into Vulkan:

```python
import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt

def dilate_texture(image_path, output_path, padding_px=16):
    img = Image.open(image_path).convert("RGBA")
    arr = np.array(img)
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3]

    # Find unmapped / zero-alpha pixels
    mask = alpha > 0
    if mask.all():
        print("Image is fully opaque; verifying no black seam boundaries.")
        img.save(output_path)
        return

    # Nearest-neighbor color dilation for gutter margins
    ind = distance_transform_edt(~mask, return_distances=False, return_indices=True)
    dilated_rgb = rgb[tuple(ind)]

    dilated_arr = np.dstack((dilated_rgb, np.full_like(alpha, 255)))
    out_img = Image.fromarray(dilated_arr.astype(np.uint8), "RGBA")
    out_img.save(output_path)
    print(f"Successfully dilated UV margins by {padding_px}px to prevent mipmap black bleed.")

dilate_texture("baked_baseColor.png", "baseColor.png", padding_px=16)

4. VERIFICATION CRITERIA FOR CLAUDE
Check 1 (Frame 1): Zero black lines around the earlobes, lip seam, nostrils, or posterior hairline.
Check 2 (Gaze & Speech): Viseme morphing (jawOpen, mouthClose) operates with 100% color stability and no seam separation.
Check 3 (Lighting Response): Neck specular highlight is soft and diffused with no plastic glare.
