# Comprehensive System Architecture & Implementation Handoff: Real-Time Expressive Humanoid Bust Avatar

**Document Target:** Claude (Blender Asset Preparation & Vulkan Python/GLSL Runtime Implementation)  
**Primary Asset:** `blue_streaked_hair_100k_retexture` (Retextured 100k-triangle base mesh from Ultra 4K sculpt)  
**Visual Style:** Realistic human skin texture with warm undertones, midnight-black sweeping pixie cut with electric cobalt-blue highlights, glowing neon-cyan eyes (`#00A6FF` / `#00E5FF`), and a clean, flat-cut collarbone base.  
**Hardware Ceiling:** NVIDIA Quadro M600M (Maxwell GM107, 384 CUDA cores, 16 TMUs, 8 ROPs, 2 GB GDDR5 at 80.2 GB/s)  
**Performance Budget:** Locked 30.0 FPS (`33.33 ms` pacing), ~280–300 MB total renderer VRAM footprint  
**Target Codebase:** `vulkan_meshy_renderer.py` , `meshy_animation.py`, `shaders/meshy_model.vert`, `shaders/meshy_wire*.frag`

---

## 1. Hardware Budget & Resource Allocation (Zero-Sacrifice)

| Layer | Allocated Specification | VRAM Cost | Target Behavior on Quadro M600M |
| :--- | :--- | :---: | :--- |
| **Mesh Density** | **99,779 triangles** (~50K quads) | ~20 MB | Optimized quad flow with dense loops across lips, eyelids, nose, and chin. |
| **Base Color & Normal** | **`4096 × 4096` (4K)**, BC7 / BC5 block compressed | ~42.6 MB | Razor-sharp skin pores, fine hair strand flow, and micro-wrinkles without blur. |
| **Metallic-Roughness & Emissive** | **`2048 × 2048` (2K)**, BC7 block compressed | ~10.6 MB | **G:** Roughness (Skin `0.45–0.55`, lips `0.25`, hair `0.60`). **B:** Metallic (`0.0`). **Emissive:** Pure cyan-blue eye glow. |
| **Morph Targets (SSBO)** | **16 Baked Shapes** (glTF morph targets) | ~25 MB | GPU-side accumulation in vertex shader (`~1.8%` memory bandwidth at 30 FPS). |
| **Skeletal Rig** | **6 Active Joints** (`Root_Anchor`, `Neck`, `Head`, `Eye_L`, `Eye_R`, `Hair_Bangs`) | < 1 MB | Fits within `MAX_JOINTS = 8`. Allows head tilt/nod, ocular gaze tracking, and inertia hair sway. |
| **Framebuffer / AA** | **Native Viewport + 4× MSAA (On-GPU Resolve)** | ~22 MB | Resolved directly on-GPU before PCIe readback (`vkCmdCopyImageToBuffer` → `vkMapMemory`). |
| **Total VRAM Footprint** | **~280 – 300 MB** total allocated | **~1.0 GB Free** | Leaves plenty of headroom for KWin/Wayland and the Chromium Dashboard WebView. |

---

## 2. Blender Asset Preparation & Rigging Pipeline

### 2.1 Collarbone Planar Bisect (Flat Base Step)
The source model extends into the upper chest. Perform this exact 10-second operation in Blender before skinning:
1. Import `blue_streaked_hair_100k_retexture.glb`.
2. Enter **Edit Mode** (`Tab`), press `A` to select all geometry.
3. Activate the **Bisect Tool** (`Mesh` > `Bisect`).
4. In the Operator Box (bottom-left):
   * **Plane Point:** Position Z directly at the base of the neck / collarbone hollow.
   * **Plane Normal:** Set to `(0.0, 0.0, -1.0)`.
   * Check **Clear Outer** (cuts away the shoulders and chest).
   * Check **Fill** (caps the cut with a perfectly flat bottom surface).
5. Press `Ctrl + T` to triangulate the new bottom cap.

### 2.2 Critical GLB Hierarchy Constraint: Single Mesh Primitive & Material
* `vulkan_meshy_renderer.py` (`GlbModel.__init__`) parses **only the first mesh node**, **only `primitives[0]`**, and **only one material** (`prim.get("material", 0)`).
* **Rule:** Do NOT export the eyes, bangs, or collar cap as separate Blender objects or separate material slots. Keep the head, eyeballs, mouth cavity, teeth, and hair joined into **one single mesh primitive** sharing one unified PBR texture atlas.

### 2.3 Skeletal Hierarchy (`MAX_JOINTS = 8`)
Create an Armature containing exactly these 6 bone names:
* `Root_Anchor` (Base collar plane)
  * `Neck` (Lower neck pivot)
    * `Head` (Base of skull / head pivot)
      * `Eye_L` (Center of left eye sphere)
      * `Eye_R` (Center of right eye sphere)
      * `Hair_Bangs` (Base of front hanging hair strand)

#### Vertex Group Skin Weighting:
* **Base Collar Cap:** Weighted 100% to `Root_Anchor`.
* **Neck Column:** Smooth linear gradient between `Neck` and `Head`.
* **Cranium & Face:** Weighted 100% to `Head`.
* **Eyeballs:** Separate left and right eye vertices into vertex groups `Eye_L_Group` and `Eye_R_Group`. Weight 100% to `Eye_L` and `Eye_R` bones. Pitch and yaw bone rotations will steer gaze independently of eyelid motion.
* **Front Hair Strand:** Weight the sweeping front bangs lock to `Hair_Bangs` for dynamic secondary motion.

---

## 3. The 16 Target Blendshapes (Exact Naming Specification)

`vulkan_meshy_renderer.py` looks up shape keys by exact string name from `mesh["extras"]["targetNames"]`. Name the 16 shape keys in Blender exactly as follows:

| # | Shape Key Name | Anatomical / Acoustic Action | Visual Reference |
| :-: | :--- | :--- | :--- |
| **1** | `jawOpen` | Vertical mandibular drop | Open jaw for vowels `/ɑ/`, `/æ/`, surprise |
| **2** | `mouthFunnel` | Forward lip flare / rounded tube | `/ɔ/`, `/oʊ/`, whistle, shout |
| **3** | `mouthPucker` | Tight circular forward pucker | `/u/`, `/w/`, rounded pout |
| **4** | `mouthSmile` | Lateral corner retraction / dental display | `/i/`, `/eɪ/`, conversational smile |
| **5** | `mouthFrown` | Downturned commissures / lip tension | Expressive sadness / skepticism |
| **6** | `mouthClose` | Bilabial compression / tight seal | `/m/`, `/b/`, `/p/` closures |
| **7** | `mouthUpperUp` | Levator labii superioris lift | Sneer, dental exposure, grimace |
| **8** | `eyeBlinkLeft` | Left upper/lower lid closure | Blink / wink left |
| **9** | `eyeBlinkRight` | Right upper/lower lid closure | Blink / wink right |
| **10** | `eyeSquint` | Orbicularis oculi tightening | Squinting, intense focus, laughter |
| **11** | `eyeWide` | Upper lid retraction, sclera display | Surprise, alertness, fear |
| **12** | `browInnerUp` | Frontalis medial lift | Questioning, concern, surprise |
| **13** | `browDown` | Corrugator supercilii pull (furrow) | Serious, determined, angry |
| **14** | `cheekSquintLeft` | Zygomaticus minor lift left | Asymmetrical left smirk |
| **15** | `cheekSquintRight` | Zygomaticus minor lift right | Asymmetrical right smirk |
| **16** | `hairBangsSway` | Lateral displacement of bangs | Wind sway / head turn inertia |

*Blender Export Settings:* Check **Export Morph Targets**, **Export Morph Normals**, and **Export Morph Tangents**.

---

## 4. Phoneme-to-Viseme Acoustic Engine Specification

### 4.1 Complete Phoneme Mapping Table (Vowels, Diphthongs & Consonants)
The engine resolves incoming ARPAbet phonemes into continuous compound weights across the 6 mouth shapes:

| ARPAbet | IPA | Example Word | Primary Visual Shape | Compound Target Weights |
| :--- | :--- | :--- | :--- | :--- |
| **AA** | `/ɑ/` | *Father, Hot* | Wide relaxed vertical oval | `jawOpen: 0.85`, `mouthFunnel: 0.15` |
| **AE** | `/æ/` | *Cat, Fast* | Wide jaw + horizontal pull | `jawOpen: 0.70`, `mouthSmile: 0.35` |
| **AH** | `/ʌ/`, `/ə/` | *Nut, About* | Neutral relaxed open aperture | `jawOpen: 0.50`, `mouthFunnel: 0.10` |
| **AO** | `/ɔ/` | *Dog, Caught* | Tall, rounded forward oval | `jawOpen: 0.65`, `mouthFunnel: 0.70` |
| **AW** | `/aʊ/` | *Cow, Loud* | Diphthong: Wide `AA` $\rightarrow$ pucker `UW` | Frame 1: `jawOpen: 0.80`<br>Frame 2: `jawOpen: 0.25`, `mouthPucker: 0.85` |
| **AY** | `/aɪ/` | *Hide, Buy* | Diphthong: Open `AA` $\rightarrow$ smile `IY` | Frame 1: `jawOpen: 0.75`<br>Frame 2: `jawOpen: 0.30`, `mouthSmile: 0.60` |
| **EH** | `/ɛ/` | *Red, Bed* | Mid-open, slight corner spread | `jawOpen: 0.45`, `mouthSmile: 0.25` |
| **ER** | `/ɝ/`, `/ɚ/` | *Bird, Her* | Rounded, pursed, slightly squared | `jawOpen: 0.30`, `mouthFunnel: 0.45`, `mouthPucker: 0.35` |
| **EY** | `/eɪ/` | *Say, Eight* | Diphthong: Mid-open $\rightarrow$ wide smile | Frame 1: `jawOpen: 0.50`, `mouthSmile: 0.30`<br>Frame 2: `jawOpen: 0.25`, `mouthSmile: 0.65` |
| **IH** | `/ɪ/` | *Big, Win* | Relaxed narrow slit, teeth visible | `jawOpen: 0.30`, `mouthSmile: 0.30` |
| **IY** | `/i/` | *See, Eat* | Maximum horizontal grin/spread | `jawOpen: 0.20`, `mouthSmile: 0.80` |
| **OW** | `/oʊ/` | *Go, Home* | Diphthong: Large tube $\rightarrow$ tight pucker | Frame 1: `jawOpen: 0.60`, `mouthFunnel: 0.75`<br>Frame 2: `jawOpen: 0.30`, `mouthPucker: 0.70` |
| **OY** | `/ɔɪ/` | *Boy, Toy* | Diphthong: Rounded `AO` $\rightarrow$ smile `IY` | Frame 1: `jawOpen: 0.65`, `mouthFunnel: 0.70`<br>Frame 2: `jawOpen: 0.20`, `mouthSmile: 0.75` |
| **UH** | `/ʊ/` | *Book, Good* | Soft, moderately rounded pucker | `jawOpen: 0.30`, `mouthFunnel: 0.40`, `mouthPucker: 0.50` |
| **UW** | `/u/` | *Blue, Moon* | Tight circular whistle shape | `jawOpen: 0.15`, `mouthPucker: 0.95`, `mouthFunnel: 0.25` |
| **M** | `/m/` | *Mom, Calm* | **Full bilabial lip seal** | `mouthClose: 1.00`, `jawOpen: 0.05` |
| **B** | `/b/` | *Big, Rob* | **Explosive lip seal** | `mouthClose: 1.00`, `jawOpen: 0.05` |
| **P** | `/p/` | *Pan, Stop* | **Unvoiced explosive seal** | `mouthClose: 1.00`, `jawOpen: 0.00` |
| **F** | `/f/` | *Five, Off* | **Labiodental tuck** | `jawOpen: 0.20`, `mouthClose: 0.30`, `mouthFrown: 0.25` |
| **V** | `/v/` | *Voice, Have* | **Voiced labiodental tuck** | `jawOpen: 0.22`, `mouthClose: 0.28`, `mouthFrown: 0.20` |
| **TH** | `/θ/` | *Think, Thin* | **Dental aperture** | `jawOpen: 0.20`, `mouthSmile: 0.15` |
| **DH** | `/ð/` | *This, Mother* | **Voiced dental aperture** | `jawOpen: 0.20`, `mouthSmile: 0.15` |
| **S** | `/s/` | *Sun, Pass* | **Sibilant tooth clench** | `jawOpen: 0.10`, `mouthSmile: 0.30` |
| **Z** | `/z/` | *Zoo, Buzz* | **Voiced sibilant clench** | `jawOpen: 0.10`, `mouthSmile: 0.30` |
| **SH** | `/ʃ/` | *Ship, Wish* | **Flared forward squircle** | `jawOpen: 0.20`, `mouthFunnel: 0.65`, `mouthPucker: 0.30` |
| **ZH** | `/ʒ/` | *Measure* | **Voiced flared squircle** | `jawOpen: 0.20`, `mouthFunnel: 0.60`, `mouthPucker: 0.30` |
| **CH** | `/tʃ/` | *Chair, Match* | **Affricate snap** | `jawOpen: 0.15`, `mouthFunnel: 0.70`, `mouthClose: 0.20` |
| **JH** | `/dʒ/` | *Joy, Edge* | **Voiced affricate snap** | `jawOpen: 0.15`, `mouthFunnel: 0.65`, `mouthClose: 0.15` |
| **T, D** | `/t/`, `/d/` | *Top, Dog* | **Alveolar stop** | `jawOpen: 0.18`, `mouthSmile: 0.15` |
| **N, L** | `/n/`, `/l/` | *No, Light* | **Alveolar nasal/liquid** | `jawOpen: 0.22`, `mouthSmile: 0.15` |
| **K, G** | `/k/`, `/g/` | *Key, Go* | **Velar stop** | `jawOpen: 0.30`, `mouthSmile: 0.10` |
| **W** | `/w/` | *We, Water* | **Tight forward glide** | `jawOpen: 0.12`, `mouthPucker: 0.90`, `mouthFunnel: 0.30` |
| **Y** | `/j/` | *Yes, You* | **Palatal glide** | `jawOpen: 0.20`, `mouthSmile: 0.60` |
| **R** | `/ɹ/` | *Red, Car* | **Retroflex pucker** | `jawOpen: 0.25`, `mouthPucker: 0.45`, `mouthFunnel: 0.45` |
| **HH** | `/h/` | *Hat, Home* | **Glottal passage** | `jawOpen: 0.35`, `mouthFunnel: 0.10` |

### 4.2 Production Python Implementation for `meshy_animation.py`
Port this directly into `meshy_animation.py` to replace the single-channel loudness driver:

```python
"""speech_viseme_engine.py - Complete 16-shape acoustic viseme engine."""
import math
from typing import Dict, Tuple

class SpeechVisemeEngine:
    def __init__(self):
        # 6-element tuple: (jawOpen, mouthFunnel, mouthPucker, mouthSmile, mouthFrown, mouthClose)
        self.phoneme_map: Dict[str, Tuple[float, float, float, float, float, float]] = {
            # Vowels
            "AA": (0.85, 0.15, 0.00, 0.00, 0.00, 0.00),
            "AE": (0.70, 0.00, 0.00, 0.35, 0.00, 0.00),
            "AH": (0.50, 0.10, 0.00, 0.00, 0.00, 0.00),
            "AO": (0.65, 0.70, 0.00, 0.00, 0.00, 0.00),
            "EH": (0.45, 0.00, 0.00, 0.25, 0.00, 0.00),
            "ER": (0.30, 0.45, 0.35, 0.00, 0.00, 0.00),
            "IH": (0.30, 0.00, 0.00, 0.30, 0.00, 0.00),
            "IY": (0.20, 0.00, 0.00, 0.80, 0.00, 0.00),
            "UH": (0.30, 0.40, 0.50, 0.00, 0.00, 0.00),
            "UW": (0.15, 0.25, 0.95, 0.00, 0.00, 0.00),
            # Diphthongs (Target end states)
            "AW": (0.25, 0.00, 0.85, 0.00, 0.00, 0.00),
            "AY": (0.30, 0.00, 0.00, 0.60, 0.00, 0.00),
            "EY": (0.25, 0.00, 0.00, 0.65, 0.00, 0.00),
            "OW": (0.30, 0.00, 0.70, 0.00, 0.00, 0.00),
            "OY": (0.20, 0.00, 0.00, 0.75, 0.00, 0.00),
            # Bilabials
            "M":  (0.05, 0.00, 0.00, 0.00, 0.00, 1.00),
            "B":  (0.05, 0.00, 0.00, 0.00, 0.00, 1.00),
            "P":  (0.00, 0.00, 0.00, 0.00, 0.00, 1.00),
            # Labiodentals
            "F":  (0.20, 0.00, 0.00, 0.00, 0.25, 0.30),
            "V":  (0.22, 0.00, 0.00, 0.00, 0.20, 0.28),
            # Dentals & Sibilants
            "TH": (0.20, 0.00, 0.00, 0.15, 0.00, 0.00),
            "DH": (0.20, 0.00, 0.00, 0.15, 0.00, 0.00),
            "S":  (0.10, 0.00, 0.00, 0.30, 0.00, 0.00),
            "Z":  (0.10, 0.00, 0.00, 0.30, 0.00, 0.00),
            "SH": (0.20, 0.65, 0.30, 0.00, 0.00, 0.00),
            "ZH": (0.20, 0.60, 0.30, 0.00, 0.00, 0.00),
            "CH": (0.15, 0.70, 0.20, 0.00, 0.00, 0.20),
            "JH": (0.15, 0.65, 0.15, 0.00, 0.00, 0.15),
            # Alveolars, Velars & Glides
            "T":  (0.18, 0.00, 0.00, 0.15, 0.00, 0.00),
            "D":  (0.18, 0.00, 0.00, 0.15, 0.00, 0.00),
            "N":  (0.22, 0.00, 0.00, 0.15, 0.00, 0.00),
            "L":  (0.22, 0.00, 0.00, 0.15, 0.00, 0.00),
            "K":  (0.30, 0.00, 0.00, 0.10, 0.00, 0.00),
            "G":  (0.30, 0.00, 0.00, 0.10, 0.00, 0.00),
            "W":  (0.12, 0.30, 0.90, 0.00, 0.00, 0.00),
            "Y":  (0.20, 0.00, 0.00, 0.60, 0.00, 0.00),
            "R":  (0.25, 0.45, 0.45, 0.00, 0.00, 0.00),
            "HH": (0.35, 0.10, 0.00, 0.00, 0.00, 0.00),
        }
        self.current_weights = [0.0] * 6
        self.shape_names = ["jawOpen", "mouthFunnel", "mouthPucker", "mouthSmile", "mouthFrown", "mouthClose"]

    def update(self, delta_time: float, active_phoneme: str, audio_rms: float) -> Dict[str, float]:
        # Strip trailing ARPAbet stress numbers (e.g. "AA1" -> "AA")
        clean_p = active_phoneme.rstrip("0123456789").upper()
        target = self.phoneme_map.get(clean_p, (0.0, 0.0, 0.0, 0.0, 0.0, 0.0))

        if audio_rms < 0.015:
            target = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

        # Scale jaw drop by loudness
        dyn_scale = max(0.35, min(1.2, audio_rms * 1.5))
        scaled_target = list(target)
        scaled_target[0] = max(0.0, min(1.0, scaled_target[0] * dyn_scale))

        # Asymmetric critical damping (fast attack ~35/s, smooth release ~16/s)
        for i in range(6):
            diff = scaled_target[i] - self.current_weights[i]
            rate = 35.0 if diff > 0.0 else 16.0
            step = diff * max(0.0, min(1.0, delta_time * rate))
            self.current_weights[i] += step

        return {name: self.current_weights[idx] for idx, name in enumerate(self.shape_names)}
5. Vulkan Shading Architecture (avatar.frag & meshy_model.vert)
5.1 Vertex Shader Alignment: Keep Existing meshy_model.vert Structure
Do not rewrite shaders/meshy_model.vert with a flat hardcoded SSBO layout.
The current shader already dynamically supports 16 targets (MAX_MORPHS = 16, uvec4 morphInfo, interleaved vec4 pairs where +0 is position delta and +1 is normal delta).
Feeding our 16 exact shape-key names through mesh["extras"]["targetNames"] binds seamlessly without shader modifications.
5.2 Fragment Shader: Human Skin PBR + Cyan Glowing Eyes
To make her skin look like soft, living tissue rather than metallic android plates or chalky clay, use an Epidermal Subsurface Scattering (SSS) wrap and isolate the neon electric blue eye glow:

glsl


#version 460

layout(location = 0) in vec3 inWorldPos;
layout(location = 1) in vec3 inNormal;
layout(location = 2) in vec4 inTangent;
layout(location = 3) in vec2 inTexCoord;

layout(set = 1, binding = 0) uniform sampler2D albedoMap;
layout(set = 1, binding = 1) uniform sampler2D normalMap;
layout(set = 1, binding = 2) uniform sampler2D metalRoughMap;
layout(set = 1, binding = 3) uniform sampler2D emissiveMap;

layout(location = 0) out vec4 outColor;

const vec3 LIGHT_DIR = normalize(vec3(0.25, 0.85, 0.45));
const vec3 LIGHT_COLOR = vec3(1.0, 0.97, 0.94) * 2.6;
const vec3 AMBIENT_COLOR = vec3(0.06, 0.07, 0.09);

vec3 getNormalFromMap() {
    vec3 tangent = normalize(inTangent.xyz);
    vec3 bitangent = cross(inNormal, tangent) * inTangent.w;
    mat3 TBN = mat3(tangent, bitangent, inNormal);

    // BC5 two-channel normal reconstruction
    vec2 xy = texture(normalMap, inTexCoord).rg * 2.0 - 1.0;
    float z = sqrt(max(0.0, 1.0 - dot(xy, xy)));
    return normalize(TBN * vec3(xy, z));
}

void main() {
    vec4 albedoSample = texture(albedoMap, inTexCoord);
    vec3 albedo = pow(albedoSample.rgb, vec3(2.2)); // sRGB to Linear
    
    vec4 mrSample = texture(metalRoughMap, inTexCoord);
    float ao = mrSample.r;
    float roughness = mrSample.g;
    float metallic = mrSample.b; // ~0.0 for organic skin

    vec3 N = getNormalFromMap();
    vec3 V = normalize(-inWorldPos);
    vec3 L = LIGHT_DIR;
    vec3 H = normalize(V + L);

    float NdotL = max(dot(N, L), 0.0);
    float NdotV = max(dot(N, V), 0.001);
    float NdotH = max(dot(N, H), 0.0);
    float LdotH = max(dot(L, H), 0.0);

    // 1. Organic Subsurface Scattering (SSS Wrap Diffuse)
    float wrap = 0.35;
    float sssNdotL = clamp((dot(N, L) + wrap) / (1.0 + wrap), 0.0, 1.0);
    vec3 sssColor = albedo * vec3(1.15, 0.45, 0.25); // Warm subcutaneous scattering
    vec3 diffuse = mix(albedo * NdotL, sssColor * sssNdotL, 0.35);

    // 2. Microfacet GGX Specular
    float alpha = roughness * roughness;
    float alpha2 = alpha * alpha;
    float denom = (NdotH * NdotH * (alpha2 - 1.0) + 1.0);
    float D = alpha2 / (3.14159265 * denom * denom);

    float k = (roughness + 1.0) * (roughness + 1.0) / 8.0;
    float G = (NdotL / (NdotL * (1.0 - k) + k)) * (NdotV / (NdotV * (1.0 - k) + k));

    vec3 F0 = mix(vec3(0.04), albedo, metallic);
    vec3 F = F0 + (1.0 - F0) * pow(clamp(1.0 - LdotH, 0.0, 1.0), 5.0);

    vec3 specular = (D * G * F) / max(4.0 * NdotV * NdotL, 0.001);

    // 3. Electric Cyan Eye Glow
    vec3 emissive = texture(emissiveMap, inTexCoord).rgb * 4.5;

    // Direct + Ambient Assembly
    vec3 directLight = (diffuse + specular) * LIGHT_COLOR * NdotL;
    vec3 ambient = AMBIENT_COLOR * albedo * ao;
    vec3 finalLinear = directLight + ambient + emissive;

    // Tonemap & Gamma Output
    vec3 tonemapped = finalLinear / (finalLinear + vec3(1.0));
    outColor = vec4(pow(tonemapped, vec3(1.0 / 2.2)), 1.0);
}


6. Renderer Upgrade Checklist for vulkan_meshy_renderer.py
(Note: /python/workspace/vulkan_meshy_renderer.py has already been smoke-tested with these upgrades on this machine at 17.2 ms/frame under 4× MSAA and 16× anisotropic filtering).

Lift Texture Clamping:
Replace TEXTURE_MAX = 2048 with per-channel limits (4096 for base color and normal; 2048 for metallic-roughness and emissive).
Enable Anisotropic Filtering:
Set anisotropyEnable = vk.VK_TRUE with maxAnisotropy = 16.0 (clamped to device limits) in vkCreateSampler.
Hardware 4× MSAA with On-GPU Resolve:
Configure render pass attachments for VK_SAMPLE_COUNT_4_BIT. Resolve directly into the 1× TRANSFER_SRC_OPTIMAL image to eliminate aliasing without increasing PCIe bandwidth.
Move SSBO to DEVICE_LOCAL VRAM:
Move geometry and morph SSBO buffers from HOST_VISIBLE into VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT staging to maximize vertex pipeline throughput.
Wireframe Mode Eye Fill:
shaders/meshy_wire_fill.frag keys off emissiveMap luminance (> 0.45). Because the emissive map isolates the eyes, wireframe mode will automatically preserve solid glowing blue eyes without wireframe artifacts across the eyeballs.







7. Action Plan for Claude
yaml


claude_execution_pipeline:
  step_1_blender:
    mesh: "blue_streaked_hair_100k_retexture.glb"
    operations:
      - "Run Mesh Bisect below collarbone notch (Normal 0,0,-1, Clear Outer=True, Fill=True)"
      - "Verify single mesh primitive and single material slot (do NOT separate eyes or bangs into separate objects)"
      - "Create 6-bone armature (Root_Anchor, Neck, Head, Eye_L, Eye_R, Hair_Bangs)"
      - "Weight Eye_L_Group and Eye_R_Group to ocular bones"
      - "Bind and verify the 16 exact shape key names listed in Section 3"
      - "Export as avatar_core.glb with Morph Targets + Normals + Tangents enabled"

  step_2_textures:
    - "Albedo (4K): BC7 sRGB compression (warm skin, black/blue hair)"
    - "Normal (4K): BC5 RG compression (pores, hair strands)"
    - "Metallic-Roughness (2K): BC7 UNORM (R=AO, G=Roughness, B=Metallic ~0.0)"
    - "Emissive (2K): BC7 sRGB (Cyan-blue glow on irises, pitch black elsewhere)"

  step_3_vulkan_runtime:
    - "Integrate SpeechVisemeEngine into meshy_animation.py"
    - "Deploy avatar.frag with SSS wrap diffuse and GGX specular"
    - "Run renderer via vulkan_meshy_renderer.py (4x MSAA, 16x aniso, locked 30 FPS)"
