#version 450
// Fixed version of the Meshy handoff fragment shader. Changes are listed in README.md.
//
// Texture formats the engine must use (glTF 2.0 rules):
//   baseColorMap          VK_FORMAT_R8G8B8A8_SRGB   (hardware decodes sRGB -> linear on sampling)
//   emissiveMap           VK_FORMAT_R8G8B8A8_SRGB
//   metallicRoughnessMap  VK_FORMAT_R8G8B8A8_UNORM  (G = roughness, B = metallic)
//   normalMap             VK_FORMAT_R8G8B8A8_UNORM
// Missing textures: bind a 1x1 white texture (and a 1x1 (128,128,255) texture for normalMap).
// The raw Meshy GLB has no emissive texture, so bind white and set emissiveFactor in the material.
//
// Output: this shader applies tonemapping and gamma itself, so the swapchain must be a UNORM
// format (for example VK_FORMAT_B8G8R8A8_UNORM, which vulkan_window.py picks). With an _SRGB
// swapchain, remove the final pow() or the image is gamma-corrected twice.

layout(location = 0) in vec3 inWorldPos;
layout(location = 1) in vec3 inNormal;
layout(location = 2) in vec2 inTexCoord;

layout(set = 1, binding = 0) uniform sampler2D baseColorMap;
layout(set = 1, binding = 1) uniform sampler2D metallicRoughnessMap;
layout(set = 1, binding = 2) uniform sampler2D normalMap;
layout(set = 1, binding = 3) uniform sampler2D emissiveMap;

// glTF material factors (std140). Defaults for the raw Meshy GLB:
// baseColorFactor = (1,1,1,1), metallicFactor = 1, roughnessFactor = 1, normalScale = 1,
// emissiveFactor = (0,0,0).
layout(set = 1, binding = 4) uniform MaterialUBO {
   vec4  baseColorFactor;
   vec4  emissiveFactor;   // rgb = emissive factor (may exceed 1 for bloom), a = unused
   float metallicFactor;
   float roughnessFactor;
   float normalScale;
} material;

layout(set = 0, binding = 0) uniform SceneUBO {
   mat4 view;
   mat4 proj;
   vec3 cameraPos;
} scene;

layout(location = 0) out vec4 outColor;

const float PI = 3.14159265359;

vec3 getNormalFromMap(vec3 geometricNormal) {
   vec3 tangentNormal = texture(normalMap, inTexCoord).xyz * 2.0 - 1.0;
   tangentNormal.xy *= material.normalScale;

   // The Meshy GLB has no TANGENT attribute, so build the tangent frame from screen derivatives.
   vec3 Q1  = dFdx(inWorldPos);
   vec3 Q2  = dFdy(inWorldPos);
   vec2 st1 = dFdx(inTexCoord);
   vec2 st2 = dFdy(inTexCoord);

   vec3 N   = geometricNormal;
   vec3 T   = normalize(Q1 * st2.t - Q2 * st1.t);
   vec3 B   = -normalize(cross(N, T));
   mat3 TBN = mat3(T, B, N);

   return normalize(TBN * tangentNormal);
}

float distributionGGX(vec3 N, vec3 H, float roughness) {
   float a = roughness * roughness;
   float a2 = a * a;
   float NdotH = max(dot(N, H), 0.0);
   float NdotH2 = NdotH * NdotH;
   float denom = (NdotH2 * (a2 - 1.0) + 1.0);
   return a2 / (PI * denom * denom);
}

float geometrySchlickGGX(float NdotV, float roughness) {
   float r = (roughness + 1.0);
   float k = (r * r) / 8.0;
   return NdotV / (NdotV * (1.0 - k) + k);
}

float geometrySmith(vec3 N, vec3 V, vec3 L, float roughness) {
   float NdotV = max(dot(N, V), 0.0);
   float NdotL = max(dot(N, L), 0.0);
   return geometrySchlickGGX(NdotV, roughness) * geometrySchlickGGX(NdotL, roughness);
}

vec3 fresnelSchlick(float cosTheta, vec3 F0) {
   return F0 + (1.0 - F0) * pow(clamp(1.0 - cosTheta, 0.0, 1.0), 5.0);
}

void main() {
   // sRGB textures are already linear here (see format notes above): no pow(2.2).
   vec4 albedoSample = texture(baseColorMap, inTexCoord) * material.baseColorFactor;
   vec3 albedo = albedoSample.rgb;

   // glTF: G channel = roughness, B channel = metallic.
   vec4 mrSample   = texture(metallicRoughnessMap, inTexCoord);
   float roughness = clamp(mrSample.g * material.roughnessFactor, 0.04, 1.0);
   float metallic  = clamp(mrSample.b * material.metallicFactor, 0.0, 1.0);

   vec3 emissive = texture(emissiveMap, inTexCoord).rgb * material.emissiveFactor.rgb;

   // The Meshy material is double-sided: flip the normal for back faces.
   vec3 geometricNormal = normalize(inNormal);
   if (!gl_FrontFacing) geometricNormal = -geometricNormal;

   vec3 N = getNormalFromMap(geometricNormal);
   vec3 V = normalize(scene.cameraPos - inWorldPos);

   vec3 F0 = vec3(0.04);
   F0 = mix(F0, albedo, metallic);

   // Single Key Light
   vec3 lightPos = scene.cameraPos + vec3(1.0, 2.0, 2.0);
   vec3 L = normalize(lightPos - inWorldPos);
   vec3 H = normalize(V + L);

   float NdotL = max(dot(N, L), 0.0);

   float NDF = distributionGGX(N, H, roughness);
   float G   = geometrySmith(N, V, L, roughness);
   vec3  F   = fresnelSchlick(max(dot(H, V), 0.0), F0);

   vec3 numerator    = NDF * G * F;
   float denominator = 4.0 * max(dot(N, V), 0.0) * NdotL + 0.0001;
   vec3 specular     = numerator / denominator;

   vec3 kS = F;
   vec3 kD = vec3(1.0) - kS;
   kD *= 1.0 - metallic;

   vec3 radiance = vec3(3.0);
   vec3 Lo = (kD * albedo / PI + specular) * radiance * NdotL;

   vec3 ambient = vec3(0.03) * albedo;
   vec3 color = ambient + Lo + emissive;

   // HDR Tonemapping (Reinhard) & Gamma Correction for a UNORM swapchain
   color = color / (color + vec3(1.0));
   color = pow(color, vec3(1.0 / 2.2));

   outColor = vec4(color, albedoSample.a);
}
