#version 450
// Meshy GLB in Column 3: linear blend skinning (bind pose from the GLB's skin), world-space outputs.
layout(location = 0) in vec3 inPos;
layout(location = 1) in vec3 inNormal;
layout(location = 2) in vec2 inUV;
layout(location = 3) in uvec4 inJoints;
layout(location = 4) in vec4 inWeights;
layout(location = 5) in vec4 inTangent;   // glTF TANGENT (xyz, w = bitangent sign); all zero when the GLB has none

layout(set = 0, binding = 0) uniform Frame {
    mat4 view;
    mat4 proj;
    mat4 joints[8];
    vec4 cameraPos;
    vec4 baseColorFactor;
    vec4 emissiveFactor;
    vec4 mrn;            // x metallic factor, y roughness factor, z normal scale
    vec4 morphWeights[4]; // up to 16 morph target weights, GLB target order
    uvec4 morphInfo;      // x vertex count, y target count
} f;

// Morph deltas: deltas[(target * vertexCount + vertex) * 2 + 0] position, + 1 normal.
layout(std430, set = 0, binding = 5) readonly buffer Morphs { vec4 deltas[]; } morphs;

layout(location = 0) out vec3 vWorld;
layout(location = 1) out vec3 vNormal;
layout(location = 2) out vec2 vUV;
layout(location = 3) out vec4 vTangent;

void main() {
    mat4 skin = inWeights.x * f.joints[inJoints.x] + inWeights.y * f.joints[inJoints.y] +
                inWeights.z * f.joints[inJoints.z] + inWeights.w * f.joints[inJoints.w];
    vec3 pos = inPos;
    vec3 nrm = inNormal;
    uint vcount = f.morphInfo.x;
    for (uint t = 0u; t < min(f.morphInfo.y, 16u); ++t) {
        float w = f.morphWeights[t >> 2][t & 3u];
        if (abs(w) > 0.0001) {
            uint i = (t * vcount + uint(gl_VertexIndex)) * 2u;
            pos += morphs.deltas[i].xyz * w;
            nrm += morphs.deltas[i + 1u].xyz * w;
        }
    }
    vec4 world = skin * vec4(pos, 1.0);
    vWorld = world.xyz;
    vNormal = mat3(skin) * nrm;
    vUV = inUV;
    vTangent = vec4(mat3(skin) * inTangent.xyz, inTangent.w);
    gl_Position = f.proj * f.view * world;
}
