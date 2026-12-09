#version 450
#extension GL_GOOGLE_include_directive : require
// Wireframe 2 pre-pass: depth for hidden-line removal; the eyes (clear socket, white cornea, exact shapes);
// brows solid white, exact shapes. Everything else writes nothing visible (premultiplied 0).
layout(location = 0) in vec3 vWorld;
layout(location = 1) in vec3 vNormal;
layout(location = 2) in vec2 vUV;
layout(location = 3) flat in uint vFlags;
layout(location = 7) in vec3 vHead;
layout(location = 8) in vec3 vRest;
layout(location = 9) flat in vec3 vCam;
#include "meshy_wire2_eyes.glsl"
layout(location = 0) out vec4 outColor;

void main() {
    vec3 eye;
    float cov = eyeCover(vHead, vCam, eye);
    float brow = browCover(vRest) * float((vFlags & 1u) == 0u);
    float lid = lidCover(vHead, vRest, vCam) * float((vFlags & 1u) == 0u || cov < 0.5);
    vec4 base = mix(vec4(0.0), vec4(vec3(0.05, 0.19, 0.38) * 0.9, 0.9), lid);   // closing lids: filled skin
    base = mix(base, vec4(vec3(0.93), 1.0), brow);                      // brows: solid white, clean edge
    outColor = mix(base, vec4(eye, eye.r), cov);      // socket transparent (premultiplied 0), cornea white
}
