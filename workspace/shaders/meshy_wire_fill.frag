#version 450
// Wireframe pre-pass: writes depth for hidden-line removal and fills the glowing eyes solid blue.
// Eyes are the brightest emissive texels (linear > ~0.5); ear rings and neck accents stay below 0.2.
layout(location = 0) in vec3 vWorld;
layout(location = 1) in vec3 vNormal;
layout(location = 2) in vec2 vUV;
layout(set = 0, binding = 4) uniform sampler2D emissiveMap;   // _SRGB: sampled as linear
layout(location = 0) out vec4 outColor;

void main() {
    vec3 e = texture(emissiveMap, vUV).rgb;
    float eye = smoothstep(0.40, 0.55, max(e.r, max(e.g, e.b)));
    outColor = vec4(vec3(0.62, 0.95, 1.0) * eye, eye);         // premultiplied; 0 elsewhere
}
