#version 450
// glTF metallic-roughness PBR with key / fill / back lights, rim and emissive.
// Output is premultiplied RGBA: the model is opaque (alpha 1), the cleared background stays alpha 0.
layout(location = 0) in vec3 vWorld;
layout(location = 1) in vec3 vNormal;
layout(location = 2) in vec2 vUV;
layout(location = 3) in vec4 vTangent;     // MikkTSpace tangent from the GLB (zero vector: none)

layout(set = 0, binding = 0) uniform Frame {
    mat4 view;
    mat4 proj;
    mat4 joints[8];
    vec4 cameraPos;
    vec4 baseColorFactor;
    vec4 emissiveFactor;
    vec4 mrn;
    vec4 morphWeights[4];
    uvec4 morphInfo;      // z: shading flags (bit 0 skin path), w: skin F0 as float bits
} f;
layout(set = 0, binding = 1) uniform sampler2D baseColorMap;          // _SRGB
layout(set = 0, binding = 2) uniform sampler2D metallicRoughnessMap;  // G roughness, B metallic
layout(set = 0, binding = 3) uniform sampler2D normalMap;
layout(set = 0, binding = 4) uniform sampler2D emissiveMap;           // _SRGB

layout(location = 0) out vec4 outColor;
const float PI = 3.14159265359;

vec3 perturbNormal(vec3 N) {
    vec3 t = texture(normalMap, vUV).xyz * 2.0 - 1.0;
    t.xy *= f.mrn.z;
    // Mesh tangents (MikkTSpace, glTF: B = cross(N, T) * w), Gram-Schmidt against the shading normal.
    if (dot(vTangent.xyz, vTangent.xyz) > 1e-12) {
        vec3 T = vTangent.xyz - N * dot(N, vTangent.xyz);
        if (dot(T, T) < 1e-12) return N;
        T = normalize(T);
        vec3 B = cross(N, T) * (vTangent.w < 0.0 ? -1.0 : 1.0);
        return normalize(T * t.x + B * t.y + N * t.z);
    }
    vec3 q1 = dFdx(vWorld), q2 = dFdy(vWorld);
    vec2 s1 = dFdx(vUV), s2 = dFdy(vUV);
    vec3 T = q1 * s2.t - q2 * s1.t;
    if (dot(T, T) < 1e-14) return N;
    T = normalize(T - N * dot(N, T));
    vec3 B = -normalize(cross(N, T));
    return normalize(mat3(T, B, N) * t);
}

// Skin (rendering-instructions.md 5.2): wrap diffuse with warm subcutaneous scattering, blended by
// `sss` (material extras avatar_skin_sss, passed in emissiveFactor.w; 0 for hard surfaces).
vec3 shade(vec3 N, vec3 V, vec3 L, vec3 radiance, vec3 albedo, float metallic, float roughness, float sss, float f0) {
    vec3 H = normalize(V + L);
    float NdotL = max(dot(N, L), 0.0), NdotV = max(dot(N, V), 0.0);
    float wrapNdotL = clamp((dot(N, L) + 0.35) / 1.35, 0.0, 1.0);
    float a2 = pow(roughness, 4.0);
    float d = max(dot(N, H), 0.0);
    d = d * d * (a2 - 1.0) + 1.0;
    float D = a2 / (PI * d * d);
    float k = (roughness + 1.0) * (roughness + 1.0) / 8.0;
    float G = (NdotV / (NdotV * (1.0 - k) + k)) * (NdotL / (NdotL * (1.0 - k) + k));
    vec3 F0 = mix(vec3(f0), albedo, metallic);
    vec3 F = F0 + (1.0 - F0) * pow(clamp(1.0 - max(dot(H, V), 0.0), 0.0, 1.0), 5.0);
    vec3 spec = D * G * F / (4.0 * NdotV * NdotL + 0.0001);
    vec3 kD = (vec3(1.0) - F) * (1.0 - metallic);
    vec3 diffuse = kD * albedo / PI * NdotL;
    vec3 scatter = kD * albedo * vec3(1.15, 0.45, 0.25) / PI * wrapNdotL;
    return mix(diffuse, scatter, sss) * radiance + spec * radiance * NdotL;
}

void main() {
    vec4 base = texture(baseColorMap, vUV) * f.baseColorFactor;
    vec4 mr = texture(metallicRoughnessMap, vUV);
    float roughness = clamp(mr.g * f.mrn.y, 0.04, 1.0);
    float metallic = clamp(mr.b * f.mrn.x, 0.0, 1.0);

    vec3 V = normalize(f.cameraPos.xyz - vWorld);
    vec3 N = normalize(vNormal);
    bool skinPath = (f.morphInfo.z & 1u) != 0u;
    float f0 = 0.04;
    if (skinPath) {
        // Closed 2-manifold mesh with one outward winding: the rasteriser's facing is exact, where the
        // dot(N, V) test flips interpolated normals at grazing angles and draws dark/bright seams.
        if (!gl_FrontFacing) N = -N;
        f0 = uintBitsToFloat(f.morphInfo.w);           // dielectric skin F0 (0.028)
    } else if (dot(N, V) < 0.0) {
        N = -N;                                         // double-sided material, winding-independent
    }
    N = perturbNormal(N);
    if (skinPath) {
        // Geometric specular anti-aliasing (Kaplanyan / Tokuyoshi): widen the GGX lobe by the screen-space
        // variance of the shading normal, so sub-pixel normal detail never sparkles or aliases.
        vec3 dndx = dFdx(N), dndy = dFdy(N);
        float variance = 0.25 * (dot(dndx, dndx) + dot(dndy, dndy));
        float kernel = min(2.0 * variance, 0.18);
        float a = roughness * roughness;
        roughness = sqrt(sqrt(clamp(a * a + kernel, 0.0, 1.0)));
    }

    float sss = clamp(f.emissiveFactor.w, 0.0, 1.0);
    vec3 c = vec3(0.0);
    c += shade(N, V, normalize(vec3(0.55, 0.65, 1.0)), vec3(3.2), base.rgb, metallic, roughness, sss, f0);   // key
    c += shade(N, V, normalize(vec3(-0.9, 0.15, 0.55)), vec3(1.0), base.rgb, metallic, roughness, sss, f0);  // fill
    c += shade(N, V, normalize(vec3(0.1, 0.5, -1.0)), vec3(1.6), base.rgb, metallic, roughness, sss, f0);    // back
    // AO from the metallic-roughness red channel (1.0 on every exterior texel of both GLBs; 0 in the
    // head's deep mouth pocket). It damps direct light, rim and ambient, never the emissive glow.
    float ao = clamp(mr.r, 0.0, 1.0);
    c *= ao;
    float rim = pow(1.0 - max(dot(N, V), 0.0), 3.0);
    // The icy-blue rim suits hard surfaces only; on skin (sss > 0) it drew a blue halo along the lips,
    // jaw and cheeks, so skin gets none.
    float rimAmount = 0.55 * ao * (sss > 0.0 ? 0.0 : 1.0);
    c += rim * vec3(0.45, 0.65, 0.95) * rimAmount;
    c += vec3(0.10) * base.rgb * ao;                              // ambient
    c += texture(emissiveMap, vUV).rgb * f.emissiveFactor.rgb;

    c = c / (c + vec3(1.0));                                      // Reinhard
    c = pow(c, vec3(1.0 / 2.2));                                  // UNORM target -> gamma here
    outColor = vec4(c, 1.0);
}
