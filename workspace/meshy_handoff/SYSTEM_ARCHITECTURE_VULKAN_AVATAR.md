# System Architecture & Implementation Handoff: Real-Time TTS-Driven Android in Vulkan

**Version:** 1.0.0
**Author:** Meshy AI Systems Architecture
**Target Application:** Real-Time Interactive Android Avatar
**Core Technologies:** Vulkan 1.2+, glTF 2.0 / GLB, ARKit 52 Blendshapes, Linear Blend Skinning
**Source Artifact:** `cyborg_bust_base.glb` (PBR Mesh Asset)

> Provenance: this is the "single MD file" version produced by the Meshy 3D Agent in the shared chat
> https://www.meshy.ai/agent/shared/shr_a0fe5aae3e84ddf183a9a7ae. The shared page rendered it with broken
> code fences; the fences and the pipeline diagram were repaired here. Wording and code are otherwise
> unchanged. Known problems in the content are listed in `README.md`, not fixed in place.

---

## Table of Contents
1. [System Architectural Overview](#1-system-architectural-overview)
2. [Asset Technical Specifications](#2-asset-technical-specifications)
3. [DCC Preparation Pipeline (Blender / Wrap)](#3-dcc-preparation-pipeline-blender--wrap)
4. [glTF 2.0 Binary Representation](#4-gltf-20-binary-representation)
5. [Vulkan Pipeline & Memory Layout](#5-vulkan-pipeline--memory-layout)
6. [GLSL Shader Implementations](#6-glsl-shader-implementations)
7. [TTS & Viseme Runtime Controller (C++)](#7-tts--viseme-runtime-controller-c)
8. [Procedural Motility Engine (Nodding / Tilting)](#8-procedural-motility-engine-nodding--tilting)
9. [Integration & Verification Checklist](#9-integration--verification-checklist)

---

## 1. System Architectural Overview

This system provides continuous, frame-accurate lip-sync, expressive emotes, idle blinking, and head nodding/tilting driven by streaming Text-to-Speech (TTS) audio.

```text
  [Text / Dialogue Input]
             │
             ▼
    [TTS Inference Engine]
      │                  │
(Raw PCM Audio)     (Phoneme Timestamps)
      │                  │
      ▼                  ▼
[Audio Stream]     [Viseme Classifier & Emotion Engine]
(ALSA / WASAPI)           │
                          ├─► Morph Weights Array (float[52])
                          │
[Idle / Look-At Controller]
          │                              │
 (Pitch / Yaw / Roll)                    │
          │                              │
          ▼                              ▼
   [Bone Matrices]               [Uniform Buffers]
          │                              │
          └──────────────┬───────────────┘
                         ▼
               [Vulkan Render Loop]
                         │
                         ├─► 1. Evaluate Morph Target Deltas (Local Space)
                         ├─► 2. Apply Skeletal Skinning Matrix (Joint Space)
                         ├─► 3. Rasterize with Cook-Torrance PBR Shading
                         ▼
               [Swapchain Presentation]
```

(Diagram layout reconstructed: the shared page lost its indentation.)

### Key Mathematical Sequence
Vertex transformations must be evaluated strictly in this order per frame:

$$\vec{P}_{\text{morphed}} = \vec{P}_{\text{base}} + \sum_{i=0}^{N-1} \left( w_i \cdot \Delta \vec{P}_i \right)$$

$$\vec{P}_{\text{skinned}} = \left( \sum_{j=0}^{3} \text{Weight}_j \cdot \mathbf{M}_{\text{joint}_j} \right) \cdot \begin{bmatrix} \vec{P}_{\text{morphed}} \\ 1.0 \end{bmatrix}$$

$$\vec{P}_{\text{clip}} = \mathbf{M}_{\text{proj}} \cdot \mathbf{M}_{\text{view}} \cdot \vec{P}_{\text{skinned}}$$

Where:
* $w_i \in [0.0, 1.0]$ is the real-time weight of the $i$-th blend shape.
* $\Delta \vec{P}_i$ is the position displacement vector of the $i$-th target.
* $\mathbf{M}_{\text{joint}_j}$ is the dynamic transform matrix of joint $j$.

---

## 2. Asset Technical Specifications

The asset consists of a high-fidelity female cyborg head and bust assembly.

### Material Decomposition
* **Outer Face/Skull Panels**: Smooth, high-gloss white ceramic/polycarbonate (`Metallic: 0.0`, `Roughness: 0.15`).
* **Neck Sub-structure & Pistons**: Brushed steel and chrome hydraulic cables (`Metallic: 0.9`, `Roughness: 0.25`).
* **Ocular Elements (Eyes) & Ear Transducers**: Emissive cyan-blue optical nodes (`Emissive: [0.0, 0.75, 1.0]`, High intensity for post-process Bloom).

---

## 3. DCC Preparation Pipeline (Blender / Wrap)

Because raw generative meshes are static single-frame geometries, the following steps must be applied once before loading into Vulkan:

### Step 3.1: Clean Quad Retopology
Ensure edge flow matches standard human facial topology:
* Concentric rings around the eye orbits (essential for `eyeBlinkLeft`/`eyeBlinkRight` without mesh distortion).
* Concentric rings around the mouth aperture (essential for phonemes `mouthFunnel`, `jawOpen`).

### Step 3.2: 3-Bone Neck Skeletal Rig
Create an armature with three connected joints:
1. `Chest_Anchor` (Root bone, non-moving base).
2. `Neck` (Intermediate bone; absorbs 40% of pitch/roll/yaw to deform neck cabling naturally).
3. `Head` (Terminal bone; absorbs 60% of rotation; rigid anchor for skull and face).

**Skinning Weights (`JOINTS_0`, `WEIGHTS_0`)**:
* Collar and chest plate vertices $\rightarrow$ 100% `Chest_Anchor`.
* Neck servos and pistons $\rightarrow$ Linear gradient between `Chest_Anchor`, `Neck`, and `Head`.
* Face, skull, ears, and eyes $\rightarrow$ 100% `Head`.

### Step 3.3: ARKit 52 Blendshapes Specification
Sculpt or transfer standard Apple ARKit-compatible shape keys:

| Group | Morph Target Names | Function in Engine |
| :--- | :--- | :--- |
| **Visemes (Speech)** | `jawOpen`, `mouthClose`, `mouthFunnel`, `mouthPucker`, `mouthUpperUpLeft`, `mouthUpperUpRight`, `mouthLowerDownLeft`, `mouthLowerDownRight` | Driven by TTS phoneme amplitude to articulate speech sounds |
| **Blinking & Eyes** | `eyeBlinkLeft`, `eyeBlinkRight`, `eyeSquintLeft`, `eyeSquintRight`, `eyeLookUpLeft`, `eyeLookDownLeft`, etc. | Periodic random blinks & saccades |
| **Affective / Emote** | `mouthSmileLeft`, `mouthSmileRight`, `mouthFrownLeft`, `mouthFrownRight`, `browInnerUp`, `browDownLeft`, `browDownRight` | Expressive emotion states |

Export the finished model as `cyborg_avatar_rigged.glb`.

---

## 4. glTF 2.0 Binary Representation

Ensure the exported GLB includes the following accessors:

```json
{
 "meshes": [
   {
     "primitives": [
       {
         "attributes": {
           "POSITION": 0,
           "NORMAL": 1,
           "TEXCOORD_0": 2,
           "JOINTS_0": 3,
           "WEIGHTS_0": 4
         },
         "targets": [
           { "POSITION": 5, "NORMAL": 6 }, // Morph Target 0 (jawOpen)
           { "POSITION": 7, "NORMAL": 8 }, // Morph Target 1 (mouthFunnel)
           ...
         ],
         "indices": 105,
         "material": 0
       }
     ]
   }
 ]
}
```

(Illustrative only: the `//` comments and `...` are not valid JSON.)

---

## 5. Vulkan Pipeline & Memory Layout

### Memory Buffers Overview
* **Static Vertex Buffer**: Interleaved `vec3 pos`, `vec3 norm`, `vec2 uv`, `uvec4 joints`, `vec4 weights`.
* **Morph Deltas Storage Buffer (SSBO)**: Dense buffer containing $\Delta \vec{P}$ for each vertex across all 52 targets.
  * Size = `num_targets * num_vertices * sizeof(vec4)` (16-byte aligned).
* **Dynamic Uniform Buffer (UBO)**: Updated every frame.
  * Camera Matrices (`view`, `proj`).
  * Skeletal Matrices (`mat4 jointMatrices[3]`).
  * Morph Weights (`float weights[64]`).

---

## 6. GLSL Shader Implementations

### Vertex Shader (`avatar.vert`)

See [avatar.vert](avatar.vert) (verbatim from the chat).

### Fragment Shader (`avatar.frag`)

See [avatar.frag](avatar.frag) (verbatim from the chat).

---

## 7. TTS & Viseme Runtime Controller (C++)

This controller parses audio cues, calculates active weights, and smoothly interpolates them to eliminate jitter.

See [AvatarAnimationController.hpp](AvatarAnimationController.hpp) (verbatim from the chat).

---

## 8. Procedural Motility Engine (Nodding / Tilting)

Computes the 3 skeletal transformation matrices for `Chest_Anchor`, `Neck`, and `Head`.

See [SkeletalState.hpp](SkeletalState.hpp) (verbatim from the chat).

---

## 9. Integration & Verification Checklist

Follow this linear sequence to verify runtime parity:

* **Asset Validation**:
  * Load `cyborg_bust_base.glb` into Blender.
  * Verify origin is set between collar bones: $(0, 0, 0)$.
  * Verify ARKit shape keys are present in Shape Key Inspector.
* **Vulkan Memory Alignment**:
  * Ensure uniform buffers match `std140` layout rules.
  * Ensure `MorphStorage` SSBO conforms to `std430` layout rules.
* **Shader Compilation**:
  * Compile vertex and fragment shaders using `glslangValidator -V avatar.vert -o avatar.vert.spv`.
  * Validate that shader reflection matches pipeline descriptor layout bindings.
* **Deformation Independence**:
  * Test setting `jawOpen = 1.0` while `Head_Pitch = +0.5 rad` (nodding down). Verify that mouth deformation executes in local skull space without pinching neck cables.
* **Render Pass Integrity**:
  * Verify that the blue ocular and ear elements write high values into the emissive buffer and interact with tone mapping.
