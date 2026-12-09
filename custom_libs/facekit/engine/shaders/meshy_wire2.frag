#version 450
#extension GL_GOOGLE_include_directive : require
// Wireframe 2 lines: an active circuit. White data particles run along the wires; particles bound for the
// same junction (a vertex where wires meet) arrive together and flash there. Brow wires are white; no lines over
// the eyeballs (they are filled solid white by the pre-pass).
layout(location = 0) in vec3 vWorld;
layout(location = 1) in vec3 vNormal;
layout(location = 2) in vec2 vUV;
layout(location = 3) flat in uint vFlags;
layout(location = 4) in float vT;
layout(location = 5) flat in float vSeed;
layout(location = 6) flat in float vLen;
layout(location = 7) in vec3 vHead;
layout(location = 8) in vec3 vRest;
layout(location = 9) flat in vec3 vCam;

#include "meshy_wire2_eyes.glsl"
layout(location = 0) out vec4 outColor;

void main() {
    vec3 eye;
    float cov = eyeCover(vHead, vCam, eye);                     // wires stop exactly at the eye's and brow's edge
    float brow = browCover(vRest);
    // inside the eye: no wires. Outside it (a closing lid) even eyeball wires show, so a lid reads as
    // filled with wire and never as a hole
    if (cov > 0.5 || brow > 0.5) discard;
    float t = f.mrn.w;
    float R = max(f.wireInfo.w, 1e-3);

    // Data particles: a live wire carries one particle from one end to the other every PERIOD seconds.
    // Every particle bound for the same junction shares that junction's phase (vSeed), so they all arrive
    // together: a collision, which flashes at the junction.
    const float PERIOD = 2.4;
    float pulse = 0.0, flash = 0.0;
    if ((vFlags & 16u) != 0u) {
        float cyc = fract(t / PERIOD - vSeed);                    // 0 leaving .. 1 arriving
        float s = ((vFlags & 8u) != 0u) ? 1.0 - vT : vT;           // position along the travel direction
        float ahead = (s - cyc) * vLen;                            // model units from the particle
        float head = exp(-pow(ahead / (0.0035 * R), 2.0));
        float tail = ahead < 0.0 ? 0.55 * exp(ahead / (0.03 * R)) : 0.0;
        pulse = head + tail;
        // arrival: a short flare at the target junction, brightest at the junction itself
        float since = fract(t / PERIOD - vSeed + 0.04) - 0.04;      // seconds/PERIOD around arrival
        float atTarget = 1.0 - smoothstep(0.0, 0.012 * R, (1.0 - s) * vLen);
        flash = atTarget * exp(-pow(since / 0.025, 2.0));
    }

    vec3 col = vec3(0.16, 0.58, 1.0) * 0.80;
    col += vec3(0.75, 0.92, 1.0) * clamp(pulse, 0.0, 1.0);          // the particle and its tail
    col += vec3(1.0) * flash * 4.0;                                  // collision flash at the junction
    outColor = vec4(mix(mix(min(col, vec3(1.0)), vec3(0.93), brow), eye, cov), mix(1.0, eye.r, cov));
}
