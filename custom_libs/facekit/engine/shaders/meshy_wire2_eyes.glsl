// Wireframe 2 eyes and brows: the uniform block and the exact shapes (facekit.wire.eye_shapes and
// brow_shapes). Shapes 0, 1: eyes, tested in the head's frame; 2, 3: brows, tested at the rest position (so
// they stay on the skin through every motion). Per shape (12 vec4): [0] origin, half width | [1] x axis, zmin | [2] y axis, zmax | [3..9] 28 floats:
// upper lid, lower lid, closed line, upper/lower in-between corrective (5 coefficients each, lowest power
// first, in s = x / half width), blink, in-between weight, valid | [10] cornea centre x, y, radius,
// rim depth |
// [11] shape 0: x = 1 on an eyeball head.
layout(set = 0, binding = 0) uniform Frame {
    mat4 view; mat4 proj; mat4 joints[8]; vec4 cameraPos; vec4 baseColorFactor; vec4 emissiveFactor;
    vec4 mrn; vec4 morphWeights[4]; uvec4 morphInfo;
    vec4 wireInfo;    // xyz head centre, w head radius
    vec4 eyes[48];
} f;

float eyeF(int e, int i) { return f.eyes[e * 12 + 3 + i / 4][i % 4]; }

float eyePoly(int e, int k, float s) {
    int b = k * 5;
    return eyeF(e, b) + s * (eyeF(e, b + 1) + s * (eyeF(e, b + 2) + s * (eyeF(e, b + 3) + s * eyeF(e, b + 4))));
}

// Signed distance-like value of p (head frame) to shape e, in model units: > 0 inside; cornea: the same
// for the cornea disc. On an eyeball head (decal) p is first carried along the camera ray onto the plane of
// the lid rim, so the eye is an exact decal as the camera sees it, whatever surface lies behind the rim
// (eyeball, lid lining); surfaces well in front of the rim (the nose) are left alone.
float eyeInside(int e, vec3 p, vec3 cam, bool decal, bool open, out float cornea) {
    cornea = -1e3;
    if (eyeF(e, 27) < 0.5) return -1e3;
    vec4 a = f.eyes[e * 12], bx = f.eyes[e * 12 + 1], by = f.eyes[e * 12 + 2], cr = f.eyes[e * 12 + 10];
    vec3 n = cross(bx.xyz, by.xyz);
    vec3 q = p - a.xyz;
    float z = dot(q, n);
    float depth = min(z - bx.w, by.w - z);
    if (decal) {
        vec3 d = p - cam;
        float dn = dot(d, n);
        if (abs(dn) > 1e-7) q = cam + d * ((cr.w - dot(cam - a.xyz, n)) / dn) - a.xyz;
        depth = min(z - bx.w, cr.w + 0.15 * a.w - z);
    }
    float x = dot(q, bx.xyz), y = dot(q, by.xyz);
    float s = x / a.w;
    float b = open ? 0.0 : eyeF(e, 25), m = open ? 0.0 : eyeF(e, 26);   // open: the eye at rest
    float c = eyePoly(e, 2, clamp(s, -1.0, 1.0));
    float top = mix(eyePoly(e, 0, s), c, b) + m * eyePoly(e, 3, s);
    float bot = mix(eyePoly(e, 1, s), c, b) + m * eyePoly(e, 4, s);
    // every term is continuous (a jump would read as a line through the antialiasing)
    float inside = min(min(min(top - y, y - bot), (1.0 - abs(s)) * a.w), depth);
    cornea = cr.z - length(vec2(x, y) - cr.xy);
    return inside;
}

// Coverage of the eye (0..1, antialiased per pixel) and its colour: black socket, white cornea.
float eyeCover(vec3 p, vec3 cam, out vec3 colour) {
    float c0, c1;
    bool decal = f.eyes[11].x > 0.5;
    float i0 = eyeInside(0, p, cam, decal, false, c0), i1 = eyeInside(1, p, cam, decal, false, c1);
    float inside = max(i0, i1), cornea = i0 >= i1 ? c0 : c1;
    float cov = clamp(inside / max(fwidth(inside), 1e-7) + 0.5, 0.0, 1.0);
    float cc = clamp(cornea / max(fwidth(cornea), 1e-7) + 0.5, 0.0, 1.0);
    colour = vec3(cc);
    return cov;
}

// Coverage of the brows (0..1, antialiased) at the rest position.
float browCover(vec3 rest) {
    float c2, c3;
    float inside = max(eyeInside(2, rest, rest, false, true, c2), eyeInside(3, rest, rest, false, true, c3));
    return clamp(inside / max(fwidth(inside), 1e-7) + 0.5, 0.0, 1.0);
}

// How much of a closing lid is at p (0..1), so a closed lid reads as filled skin under its wires instead
// of an empty hole: the open eye's area the lids now cover (weighted by the blink), and near the eyes any
// skin the motion has stretched (its triangles, and so its wires, spread apart): surface area now / at rest.
float lidCover(vec3 p, vec3 rest, vec3 cam) {
    float c0, c1;
    bool decal = f.eyes[11].x > 0.5;
    float i0 = eyeInside(0, p, cam, decal, true, c0), i1 = eyeInside(1, p, cam, decal, true, c1);
    float l0 = clamp(i0 / max(fwidth(i0), 1e-7) + 0.5, 0.0, 1.0) * clamp(eyeF(0, 25) * 1.6, 0.0, 1.0);
    float l1 = clamp(i1 / max(fwidth(i1), 1e-7) + 0.5, 0.0, 1.0) * clamp(eyeF(1, 25) * 1.6, 0.0, 1.0);
    float now = length(cross(dFdx(p), dFdy(p))), was = length(cross(dFdx(rest), dFdy(rest)));
    float stretch = smoothstep(1.1, 1.8, now / max(was, 1e-12));
    float near0 = eyeF(0, 27) > 0.5 ? clamp(1.0 + i0 / (0.7 * f.eyes[0].w), 0.0, 1.0) : 0.0;
    float near1 = eyeF(1, 27) > 0.5 ? clamp(1.0 + i1 / (0.7 * f.eyes[12].w), 0.0, 1.0) : 0.0;
    return max(max(l0, l1), stretch * max(near0, near1));
}
