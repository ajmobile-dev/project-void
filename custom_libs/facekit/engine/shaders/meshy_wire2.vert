#version 450
// Wireframe 2: draws the wire mesh (the head's own vertices, by id) for the eye/brow fill pre-pass and the
// circuit lines. Each stream vertex names a head vertex; its position, skinning and morphs are read from the
// head's vertex buffer (binding 6) and morph deltas (binding 5), so the wire follows every motion.
layout(location = 0) in uint inSrc;      // head vertex id
layout(location = 1) in uint inFlags;    // 1 eyeball, 2 brow, 8/16 circuit (lines)
layout(location = 2) in vec3 inEdge;     // x: 0/1 end of the edge, y: per-edge random, z: edge length

layout(set = 0, binding = 0) uniform Frame {
    mat4 view;
    mat4 proj;
    mat4 joints[8];
    vec4 cameraPos;
    vec4 baseColorFactor;
    vec4 emissiveFactor;
    vec4 mrn;
    vec4 morphWeights[4];
    uvec4 morphInfo;
    vec4 wireInfo;
    vec4 eyes[48];    // see meshy_wire2_eyes.glsl; eyes[11].x = 1: eyeball head (gaze joints)
} f;
layout(std430, set = 0, binding = 5) readonly buffer Morphs { vec4 deltas[]; } morphs;
layout(std430, set = 0, binding = 6) readonly buffer Verts { float v[]; } verts;   // 20 floats per vertex

layout(location = 0) out vec3 vWorld;
layout(location = 1) out vec3 vNormal;
layout(location = 2) out vec2 vUV;
layout(location = 3) flat out uint vFlags;
layout(location = 4) out float vT;
layout(location = 5) flat out float vSeed;
layout(location = 6) flat out float vLen;
layout(location = 7) out vec3 vHead;     // position in the head's own frame (eye shapes)
layout(location = 8) out vec3 vRest;     // rest position, before morphs (brow shapes)
layout(location = 9) flat out vec3 vCam; // eyeball heads: the camera in the head's frame (eye decals)

void main() {
    uint b = inSrc * 20u;
    vec3 pos = vec3(verts.v[b], verts.v[b + 1u], verts.v[b + 2u]);
    vec3 nrm = vec3(verts.v[b + 3u], verts.v[b + 4u], verts.v[b + 5u]);
    vec2 uv = vec2(verts.v[b + 6u], verts.v[b + 7u]);
    uvec4 j = uvec4(floatBitsToUint(verts.v[b + 8u]), floatBitsToUint(verts.v[b + 9u]),
                    floatBitsToUint(verts.v[b + 10u]), floatBitsToUint(verts.v[b + 11u]));
    vec4 w = vec4(verts.v[b + 12u], verts.v[b + 13u], verts.v[b + 14u], verts.v[b + 15u]);
    vRest = pos;
    uint vcount = f.morphInfo.x;
    for (uint t = 0u; t < min(f.morphInfo.y, 16u); ++t) {
        float mw = f.morphWeights[t >> 2][t & 3u];
        if (abs(mw) > 0.0001) {
            uint i = (t * vcount + inSrc) * 2u;
            pos += morphs.deltas[i].xyz * mw;
            nrm += morphs.deltas[i + 1u].xyz * mw;
        }
    }
    mat4 skin = w.x * f.joints[j.x] + w.y * f.joints[j.y] + w.z * f.joints[j.z] + w.w * f.joints[j.w];
    vec4 world = skin * vec4(pos, 1.0);
    vWorld = world.xyz;
    // the head's frame: on an eyeball head every vertex is skinned to the head (slot 0) and, around the
    // eyes, partly to a gaze joint, so undo the head alone; elsewhere the morphed rest position
    mat4 toHead = inverse(f.joints[0]);
    vHead = f.eyes[11].x > 0.5 ? (toHead * world).xyz : pos;
    vCam = (toHead * vec4(f.cameraPos.xyz, 1.0)).xyz;
    vNormal = mat3(skin) * nrm;
    vUV = uv;
    vFlags = inFlags;
    vT = inEdge.x;
    vSeed = inEdge.y;
    vLen = inEdge.z;
    gl_Position = f.proj * f.view * world;
}
