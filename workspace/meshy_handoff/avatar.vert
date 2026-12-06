#version 450
// Fixed version of the Meshy handoff vertex shader. Changes are listed in README.md.
//
// Order per vertex: morph targets (local space) -> linear blend skinning -> view/projection.
//
// Unskinned meshes (for example the raw Meshy GLB, which has no JOINTS_0/WEIGHTS_0) must still feed
// locations 3 and 4: bind a small buffer with joints = uvec4(0) and weights = vec4(1,0,0,0) at
// VK_VERTEX_INPUT_RATE_INSTANCE, and put the node/model matrix in skeleton.joints[0].

// Vertex Input
layout(location = 0) in vec3 inPos;
layout(location = 1) in vec3 inNormal;
layout(location = 2) in vec2 inTexCoord;
layout(location = 3) in uvec4 inJoints;
layout(location = 4) in vec4 inWeights;

// Per-Frame Scene Data (std140)
layout(set = 0, binding = 0) uniform SceneUBO {
   mat4 view;
   mat4 proj;
   vec3 cameraPos;
} scene;

// Final skinning matrices: jointMatrices[j] = globalJointTransform[j] * inverseBindMatrix[j]
// (see SkeletalState.hpp). Unused slots must be identity.
layout(set = 0, binding = 1) uniform SkeletonUBO {
   mat4 joints[8]; // 0: Chest_Anchor, 1: Neck, 2: Head
} skeleton;

// Morph weights from the TTS engine (std140).
// A plain float[64] would get a 16-byte stride per element under std140 and mismatch a packed
// C++ float[64], so the weights are packed four per vec4: weight i = weights[i / 4][i % 4].
layout(set = 0, binding = 2) uniform MorphUBO {
   vec4 weights[16];   // 64 slots, 0..targetCount-1 used, in the GLB's morph target order
   uint vertexCount;   // vertices in this primitive
   uint targetCount;   // morph targets in this primitive (0 = morphing disabled)
} morph;

// Morph target deltas, std430, dense layout:
//   deltas[(target * vertexCount + vertex) * 2 + 0].xyz = position delta
//   deltas[(target * vertexCount + vertex) * 2 + 1].xyz = normal delta (zero if the GLB has none)
layout(std430, set = 0, binding = 3) readonly buffer MorphStorage {
   vec4 deltas[];
} morphData;

layout(location = 0) out vec3 outWorldPos;
layout(location = 1) out vec3 outNormal;
layout(location = 2) out vec2 outTexCoord;

void main() {
   uint vId = uint(gl_VertexIndex);
   vec3 accumulatedPos = inPos;
   vec3 accumulatedNormal = inNormal;

   // 1. Evaluate Active Morph Targets (positions and normals)
   uint targetCount = min(morph.targetCount, 64u);
   for (uint i = 0u; i < targetCount; ++i) {
       float w = morph.weights[i >> 2][i & 3u];
       if (abs(w) > 0.0001) {
           uint deltaIndex = (i * morph.vertexCount + vId) * 2u;
           accumulatedPos    += morphData.deltas[deltaIndex].xyz * w;
           accumulatedNormal += morphData.deltas[deltaIndex + 1u].xyz * w;
       }
   }

   // 2. Evaluate Linear Blend Skinning
   mat4 skinMatrix =
       inWeights.x * skeleton.joints[inJoints.x] +
       inWeights.y * skeleton.joints[inJoints.y] +
       inWeights.z * skeleton.joints[inJoints.z] +
       inWeights.w * skeleton.joints[inJoints.w];

   vec4 worldPos = skinMatrix * vec4(accumulatedPos, 1.0);

   // Joints here are rotation + translation only, so mat3(skinMatrix) is a valid normal matrix
   // and avoids a 3x3 inverse per vertex (over a million vertices on the raw Meshy mesh).
   outWorldPos = worldPos.xyz;
   outNormal   = normalize(mat3(skinMatrix) * accumulatedNormal);
   outTexCoord = inTexCoord;

   gl_Position = scene.proj * scene.view * worldPos;
}
