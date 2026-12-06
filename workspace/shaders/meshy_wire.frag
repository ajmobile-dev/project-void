#version 450
// Wireframe pass for the Meshy model: bright blue lines with white "data" dots streaming down
// through them (comet head + fading tail), opaque (premultiplied alpha 1).
// No lines over the eyes, so the pre-pass's solid eye fill stays solid.
layout(location = 0) in vec3 vWorld;
layout(location = 1) in vec3 vNormal;
layout(location = 2) in vec2 vUV;

layout(set = 0, binding = 0) uniform Frame {
    mat4 view;
    mat4 proj;
    mat4 joints[8];
    vec4 cameraPos;
    vec4 baseColorFactor;
    vec4 emissiveFactor;
    vec4 mrn;            // w: animation time in seconds
    vec4 morphWeights[4];
    uvec4 morphInfo;
} f;
layout(set = 0, binding = 4) uniform sampler2D emissiveMap;
layout(location = 0) out vec4 outColor;

float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }

void main() {
    vec3 e = texture(emissiveMap, vUV).rgb;
    if (max(e.r, max(e.g, e.b)) > 0.45) discard;

    // Columns 0.1 units wide; about 45% carry a stream with their own speed and phase.
    vec2 cell = floor(vWorld.xz * 10.0);
    float h = hash(cell);
    float lit = step(0.55, h);
    float speed = 0.35 + 0.65 * hash(cell + 17.0);           // 0.35 .. 1.0 bands per second
    float phase = fract(vWorld.y * 14.0 + f.mrn.w * speed + h * 9.0);   // falls downward over time
    float dot_ = lit * pow(phase, 14.0);                   // sharp head, short fading tail
    vec3 blue = vec3(0.22, 0.72, 1.0);
    outColor = vec4(mix(blue, vec3(1.0), clamp(dot_ * 1.6, 0.0, 1.0)), 1.0);
}
