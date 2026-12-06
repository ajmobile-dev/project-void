# 🤖 System Architecture & Implementation Handoff: Real-Time TTS-Driven Android in Vulkan (first draft)

> Provenance: the FIRST version the Meshy 3D Agent produced in the shared chat
> https://www.meshy.ai/agent/shared/shr_a0fe5aae3e84ddf183a9a7ae. It was later regenerated as
> `SYSTEM_ARCHITECTURE_VULKAN_AVATAR.md`, which is the better version (its shader fixes the hard-coded
> vertex stride below). Kept for completeness; text and code are as captured, with fences repaired.

```text
Document Version: 1.0.0
Target Architecture: Real-Time Interactive Avatar (TTS / Visemes / ARKit 52 / Vulkan PBR)
Source Mesh: glb_cyborg-bust-base_b526b89d (glTF 2.0 Binary)
Render API: Vulkan 1.2+ (Cook-Torrance PBR + Compute/Vertex Morphing + Skeletal Skinning)
```

## 1. Pipeline Overview & Data Flow

```text
[Audio / Text Input]
        │
        ▼
[TTS Engine + Viseme / Emote Classifier]
 ├── Audio Stream (PCM) ───────► Audio Output Device
 └── Timestamps + Weights ─────► Frame-by-Frame Weight Vector (float[52])
                                          │
[Camera / Idle Head Controller]           │
 └── Pitch, Yaw, Roll (Quat) ───► Bone Transform Palette (mat4[3])
                                          │
                                          ▼
                               [Vulkan Uniform / SSBO Buffer]
                                          │
                                          ▼
                               [Vulkan Graphics Pipeline]
                                 ├── Step 1: Base Vertex + Morph Offsets
                                 ├── Step 2: Skinning Matrix Transform
                                 └── Step 3: PBR Fragment Shading (Metallic-Roughness + Emissive)
                                          │
                                          ▼
                                   [Vulkan Swapchain / Framebuffer]
```

## 2. Asset Preparation Phase (Blender / DCC Bridge)

The raw generated model (`cyborg_bust_base.glb`) is a static base mesh. Before feeding it to the Vulkan engine, execute these three non-destructive steps in Blender:

### A. Topology Verification & Edge Loops
* Verify circular quadded edge loops around:
  * Left and Right Palpebral fissures (eyelids for clean blinking).
  * Oral commissure and vermilion border (mouth corners and lips for visemes).
* If required, run Blender's Quad Remesher or transfer weights from an ARKit-compatible base topology using Faceform Wrap.

### B. Bone Hierarchy (Head Motion & Nodding)
Create an Armature containing 3 hierarchical bones:

```text
Root (World Base)
└── Chest_NeckBase (Stationary anchor)
     └── Neck (Interpolates pitch/yaw/roll across neck cables)
          └── Head (Drives skull, ears, and overall facial orientation)
```

Skinning Weights (`WEIGHTS_0`, `JOINTS_0`):
* Shoulders/Collar: Weighted 100% to `Chest_NeckBase`.
* Flexible hydraulic neck cables: Smooth gradient across `Neck` and `Head`.
* Skull, face, and ear assemblies: Weighted 100% to `Head`.

### C. Morph Targets (Blend Shapes)
Generate or transfer standard ARKit 52 Blendshapes onto the head mesh. Key shapes required for TTS parity:

* **TTS Speech Visemes**:
  * `jawOpen` (Primary open mouth)
  * `mouthFunnel`, `mouthPucker` (O, U sounds)
  * `mouthClose` (B, M, P phonemes)
  * `mouthUpperUpLeft`, `mouthUpperUpRight`, `mouthLowerDownLeft`, `mouthLowerDownRight`
* **Emotes / Blinking**:
  * `eyeBlinkLeft`, `eyeBlinkRight`, `eyeSquintLeft`, `eyeSquintRight`
  * `browInnerUp`, `browDownLeft`, `browDownRight`
  * `mouthSmileLeft`, `mouthSmileRight`, `mouthFrownLeft`, `mouthFrownRight`

Export format: glTF 2.0 (`.glb`) with Skins, Morph Targets, and PBR Materials enabled.

## 3. Vulkan GLB Loader Specifications

When loading the exported `.glb` using `fastgltf`, `cgltf`, or `tinygltf`:

* **Vertex Buffers**: `POSITION` (vec3), `NORMAL` (vec3), `TEXCOORD_0` (vec2), `JOINTS_0` (uvec4), `WEIGHTS_0` (vec4)
* **Morph Target Buffers** (`targets`): sparse or dense arrays of vertex position offsets ($\Delta P$) and normal offsets ($\Delta N$) per target:
  $$\Delta P_k = P_{\text{target}_k} - P_{\text{base}}$$
  Recommended storage in Vulkan: Storage Buffer (SSBO) or a 2D/3D Texture array for zero-overhead GPU indexing.
* **PBR Textures**:
  * `baseColorTexture` (sRGB)
  * `metallicRoughnessTexture` (Linear: B = Metallic, G = Roughness)
  * `emissiveTexture` (sRGB - for blue visor eyes and ear lights)
  * `normalTexture` (Linear, tangent-space normal map)

## 4. Vulkan GLSL Vertex Shader Implementation

This shader combines Morph Targets (Blend Shapes) with Linear Blend Skinning (Head Nod/Tilt) in the mathematically correct order.

```glsl
#version 450

// Vertex Attributes
layout(location = 0) in vec3 inPosition;
layout(location = 1) in vec3 inNormal;
layout(location = 2) in vec2 inTexCoord;
layout(location = 3) in uvec4 inJoints;
layout(location = 4) in vec4 inWeights;

// Uniforms & Buffers
layout(set = 0, binding = 0) uniform FrameUBO {
   mat4 view;
   mat4 proj;
   vec3 cameraPos;
} ubo;

// Dynamic Bone Transforms (Neck + Head)
layout(set = 0, binding = 1) uniform SkinningUBO {
   mat4 jointMatrices[32]; // 0: Chest, 1: Neck, 2: Head
} skinning;

// Active Morph Target Weights (Updated per frame by TTS/Emote engine)
layout(set = 0, binding = 2) uniform MorphWeightsUBO {
   float weights[64]; // weights[0..51] map to ARKit indices
} morph;

// Morph target delta offsets buffer: targets[target_id][vertex_id]
layout(std430, set = 0, binding = 3) readonly buffer MorphTargetDeltas {
   vec4 morphDeltas[]; // xyz: delta position, w: unused
} morphStorage;

layout(location = 0) out vec3 outWorldPos;
layout(location = 1) out vec3 outNormal;
layout(location = 2) out vec2 outTexCoord;

void main() {
   uint totalVertices = gl_NumWorkGroups.x; // or passed as constant
   uint vertexIndex = gl_VertexIndex;

   // --- STEP 1: Accumulate Morph Target Offsets (Blend Shapes) ---
   vec3 localPos = inPosition;
   vec3 localNormal = inNormal;

   // Iterate through active morph shapes (e.g. 52 ARKit shapes)
   for (int i = 0; i < 52; ++i) {
       float w = morph.weights[i];
       if (abs(w) > 0.001) { // Skip inactive targets for performance
           uint offsetIndex = i * 20000 + vertexIndex; // stride by vertex count
           vec3 deltaPos = morphStorage.morphDeltas[offsetIndex].xyz;
           localPos += deltaPos * w;
       }
   }

   // --- STEP 2: Skeletal Skinning (Head Tilt, Yaw, Nod) ---
   mat4 skinMatrix =
       inWeights.x * skinning.jointMatrices[inJoints.x] +
       inWeights.y * skinning.jointMatrices[inJoints.y] +
       inWeights.z * skinning.jointMatrices[inJoints.z] +
       inWeights.w * skinning.jointMatrices[inJoints.w];

   vec4 skinnedPos = skinMatrix * vec4(localPos, 1.0);
   vec3 skinnedNormal = mat3(skinMatrix) * localNormal;

   // --- STEP 3: Projection ---
   outWorldPos = skinnedPos.xyz;
   outNormal = normalize(skinnedNormal);
   outTexCoord = inTexCoord;

   gl_Position = ubo.proj * ubo.view * skinnedPos;
}
```

In the vertex shader: $\text{Final Position} = \text{SkinningMatrix} \times \left( \text{BasePos} + \sum (\text{Weight}_i \times \text{MorphOffset}_i) \right)$

## 5. TTS / Emote Runtime Controller (C++ / Pseudocode)

Connect your speech synthesis phonemes and emotions to the weights buffer:

```cpp
struct AvatarController {
   float currentWeights[52] = {0.0f};
   glm::quat headRotation = glm::quat(1.0f, 0.0f, 0.0f, 0.0f); // Pitch/Yaw/Roll

   // Call per audio frame from TTS Engine
   void updateViseme(const std::string& currentPhoneme, float audioAmplitude, float deltaTime) {
       // 1. Reset transient visemes
       float targetJawOpen = 0.0f;
       float targetPucker  = 0.0f;

       if (currentPhoneme == "AA" || currentPhoneme == "AH") {
           targetJawOpen = std::clamp(audioAmplitude * 1.2f, 0.0f, 1.0f);
       } else if (currentPhoneme == "OW" || currentPhoneme == "UW") {
           targetJawOpen = audioAmplitude * 0.6f;
           targetPucker  = 0.8f;
       }

       // Smooth interpolation to prevent jitter
       currentWeights[ARKit::jawOpen] = glm::mix(currentWeights[ARKit::jawOpen], targetJawOpen, deltaTime * 25.0f);
       currentWeights[ARKit::mouthPucker] = glm::mix(currentWeights[ARKit::mouthPucker], targetPucker, deltaTime * 25.0f);
   }

   // Call for emotional states (e.g., Happy, Inquisitive, Annoyed)
   void setEmote(EmotionState state, float intensity) {
       if (state == EmotionState::Happy) {
           currentWeights[ARKit::mouthSmileLeft]  = intensity * 0.7f;
           currentWeights[ARKit::mouthSmileRight] = intensity * 0.7f;
           currentWeights[ARKit::eyeSquintLeft]   = intensity * 0.3f;
           currentWeights[ARKit::eyeSquintRight]  = intensity * 0.3f;
       }
   }

   // Procedural Idle Head Motion (Nodding / Tilting)
   void updateHeadMotion(float time) {
       float pitch = sin(time * 1.5f) * 0.05f;  // Subtle idle nod
       float yaw   = cos(time * 0.8f) * 0.08f;  // Subtle look side-to-side
       float roll  = sin(time * 0.5f) * 0.03f;  // Curious head tilt
       headRotation = glm::quat(glm::vec3(pitch, yaw, roll));
   }
};
```

## 6. Checklist for Claude / Rendering Engineer

- [ ] Download `cyborg_bust_base.glb` from the canvas.
- [ ] Rig 3-bone chain (Chest → Neck → Head) in Blender.
- [ ] Generate ARKit 52 Morph Targets (or wrap standard human facial blendshapes).
- [ ] Verify PBR textures: Base Color, Metallic-Roughness, Normal, and Emissive.
- [ ] Implement Vulkan Descriptor Sets for Uniform Buffers (Skinning matrices + Morph weights array).
- [ ] Feed TTS phoneme output stream → map to `currentWeights[]` per frame.
- [ ] Bind audio output in sync with Vulkan presentation (`vkQueuePresentKHR`).
