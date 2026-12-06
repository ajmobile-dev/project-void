"""Rig the Meshy remeshed cyborg bust for the Vulkan avatar pipeline (Blender 5.x, run headless).

    blender -b --factory-startup --python build_rigged_avatar.py -- <remesh.blend> <emissive.png> <out_dir>

Produces in <out_dir>:
  cyborg_avatar_rigged.glb    skinned to Chest_Anchor -> Neck -> Head, with 16 morph targets
                              (jawOpen, mouthClose, eyeBlinkLeft/Right + the 12 Phase B mouth shapes
                              of bug-fixes.md 6B), upper teeth, a shaded mouth cavity, an emissive map
  cyborg_avatar_rigged.blend  the same scene, for further hand editing
  textures/                   textures as exported (base color has a small dark patch for the mouth)

Coordinates are Blender world space after applying the object transform: +Z up, face toward -Y.
All landmark numbers below were measured on Meshy_AI_cyborg_bust_10k_remesh_20261206 and are
asserted where it matters, so running this on a different mesh fails loudly instead of rigging badly.
"""

import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

blend_in, emissive_png, out_dir = sys.argv[sys.argv.index("--") + 1:][:3]
os.makedirs(os.path.join(out_dir, "textures"), exist_ok=True)

# ----------------------------------------------------------------------------------- landmarks
# Lip crease edge chain (vertex indices in the remesh .blend), left corner -> right corner.
CREASE_CHAIN = [3803, 3317, 3315, 3313, 3311, 3307, 3308]
CREASE_EXPECT = {3803: (-0.109, -0.061), 3313: (0.002, -0.058), 3308: (0.097, -0.061)}  # (x, z)

JAW_HINGE = (-0.06, 0.10)      # (y, z) of the jaw rotation axis, parallel to X
JAW_OPEN_DEG = 14.0            # full jawOpen rotation
MOUTH_CORNER_YZ = (-0.41, -0.065)
LIP_ZONE_X = 0.125             # |x| inside which the lip crease is the jaw boundary
LIP_ZONE_Y = -0.38             # ...and in front of this depth

NECK_BASE_Z = -0.60            # Chest_Anchor -> Neck joint height
HEAD_PIVOT_Z = -0.15           # Neck -> Head joint height (top of the neck)
CHEST_ROOT_Z = -0.80
HEAD_TOP_Z = 0.90
# Head/neck skin boundary: a slanted line in (y, z) from under the jaw to the base of the skull.
HEAD_BOUNDARY_A = (-0.15, -0.26)
HEAD_BOUNDARY_B = (0.38, -0.03)

CAVITY_PATCH_PX = 64           # size of the dark texture patch used by the mouth interior


def smoothstep(e0, e1, x):
    t = min(max((x - e0) / (e1 - e0), 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


# ------------------------------------------------------------------------------- scene set-up
bpy.ops.wm.open_mainfile(filepath=blend_in)
obj = bpy.data.objects["Mesh0"]
for o in bpy.context.view_layer.objects:
    o.select_set(o == obj)
bpy.context.view_layer.objects.active = obj
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
me = obj.data
assert not me.shape_keys, "expected a mesh without shape keys"

for vi, (ex, ez) in CREASE_EXPECT.items():
    co = me.vertices[vi].co
    assert abs(co.x - ex) < 0.005 and abs(co.z - ez) < 0.005, f"crease vertex {vi} moved: {co}"

# --------------------------------------------------------------------- textures and mouth patch
mat = me.materials[0]
nodes, links = mat.node_tree.nodes, mat.node_tree.links
bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")


def image_on(socket_name):
    sock = bsdf.inputs[socket_name]
    node = sock.links[0].from_node
    while node.type != "TEX_IMAGE":           # e.g. Normal Map node in between
        node = next(i for i in node.inputs if i.is_linked).links[0].from_node
    return node.image


img_base = image_on("Base Color")
img_rough = image_on("Roughness")
img_metal = image_on("Metallic")
img_normal = image_on("Normal")
W, H = img_base.size
for im in (img_rough, img_metal, img_normal):
    assert tuple(im.size) == (W, H), "all PBR maps must share one size"


def pixels(img):
    arr = np.empty(W * H * 4, dtype=np.float32)
    img.pixels.foreach_get(arr)
    return arr.reshape(H, W, 4)


base_px = pixels(img_base)

# Pick a fully black 64x64 atlas-background block whose neighbours are black too (clean mip levels).
P = CAVITY_PATCH_PX
lum = base_px[..., :3].max(axis=2)
blocks = lum.reshape(H // P, P, W // P, P).max(axis=(1, 3))
dark = blocks < 0.01
best = None
for by in range(1, dark.shape[0] - 1):
    for bx in range(1, dark.shape[1] - 1):
        if dark[by - 1:by + 2, bx - 1:bx + 3].all():          # room for cavity + teeth patches
            best = (by, bx)
            break
    if best:
        break
assert best, "no free dark block in the base color atlas for the mouth interior"
py0, px0 = best[0] * P, best[1] * P
CAVITY_UV = ((px0 + P / 2) / W, (py0 + P / 2) / H)
# Cavity patch is a gradient along u: lip side (warm dark) -> deep (near black).
CAVITY_U = {"lip": (px0 + 6) / W, "mid": (px0 + P / 2) / W, "deep": (px0 + P - 6) / W}
TEETH_UV = ((px0 + P + P / 2) / W, (py0 + P / 2) / H)
print(f"MOUTH_PATCH block={best} cavity uv={CAVITY_UV} teeth uv={TEETH_UV}")

ramp = np.linspace(0.0, 1.0, P, dtype=np.float32)[None, :, None]
lip_rgb, deep_rgb = np.array([0.20, 0.06, 0.055]), np.array([0.012, 0.008, 0.008])
cavity_rgba = np.concatenate([np.broadcast_to(lip_rgb + (deep_rgb - lip_rgb) * ramp, (P, P, 3)),
                              np.ones((P, P, 1), np.float32)], axis=2)


def paint_and_save(img, rgba, name, teeth_rgba=None):
    px = pixels(img)
    px[py0:py0 + P, px0:px0 + P] = rgba
    if teeth_rgba is not None:
        px[py0:py0 + P, px0 + P:px0 + 2 * P] = teeth_rgba
    img.pixels.foreach_set(px.ravel())
    path = os.path.abspath(os.path.join(out_dir, "textures", name))
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    if img.packed_file:
        img.unpack(method="REMOVE")
    img.filepath = path
    img.reload()
    return px


base_px = paint_and_save(img_base, cavity_rgba, "base_color.png", (0.86, 0.84, 0.78, 1.0))
paint_and_save(img_rough, (0.85, 0.85, 0.85, 1.0), "roughness.png", (0.30, 0.30, 0.30, 1.0))
paint_and_save(img_metal, (0.0, 0.0, 0.0, 1.0), "metallic.png", (0.0, 0.0, 0.0, 1.0))
paint_and_save(img_normal, (0.5, 0.5, 1.0, 1.0), "normal.png", (0.5, 0.5, 1.0, 1.0))

# Emissive map (made by make_emissive.py from the same base color) -> Emission Color.
img_emit = bpy.data.images.load(os.path.abspath(emissive_png))
img_emit.colorspace_settings.name = "sRGB"
emit_node = nodes.new("ShaderNodeTexImage")
emit_node.image = img_emit
emit_node.location = (-600, -600)
uv_input = next((n for n in nodes if n.type == "TEX_IMAGE" and n.inputs["Vector"].is_linked), None)
if uv_input:
    links.new(uv_input.inputs["Vector"].links[0].from_socket, emit_node.inputs["Vector"])
links.new(emit_node.outputs["Color"], bsdf.inputs["Emission Color"])
bsdf.inputs["Emission Strength"].default_value = 1.0
nodes.active = bsdf.inputs["Base Color"].links[0].from_node   # viewport/Workbench shows the active one

# ------------------------------------------------------------------- cut the lips, add a cavity
bm = bmesh.new()
bm.from_mesh(me)
bm.verts.ensure_lookup_table()
uv_layer = bm.loops.layers.uv.active

chain = [bm.verts[i] for i in CREASE_CHAIN]
crease_pts = sorted((v.co.x, v.co.z, v.co.y) for v in chain)          # (x, z, y) along the mouth
crease_edges = []
for a, b in zip(chain, chain[1:]):
    e = bm.edges.get((a, b))
    assert e is not None, f"crease vertices {a.index}-{b.index} are not connected"
    crease_edges.append(e)
corner_pos = {tuple(round(c, 6) for c in chain[0].co), tuple(round(c, 6) for c in chain[-1].co)}
crease_pos = {tuple(round(c, 6) for c in v.co) for v in chain}

bmesh.ops.split_edges(bm, edges=crease_edges)


def crease_z(x):
    xs = [p[0] for p in crease_pts]
    zs = [p[1] for p in crease_pts]
    return float(np.interp(x, xs, zs))


upper, lower, corners = set(), set(), set()
for v in bm.verts:
    key = tuple(round(c, 6) for c in v.co)
    if key not in crease_pos:
        continue
    if key in corner_pos:
        corners.add(v)
        continue
    fz = sum(f.calc_center_median().z for f in v.link_faces) / len(v.link_faces)
    (upper if fz > v.co.z else lower).add(v)
assert len(upper) == len(lower) == len(CREASE_CHAIN) - 2 and len(corners) == 2, "lip split failed"

mouth_verts = upper | lower | corners
mouth_boundary = [e for e in bm.edges if e.is_boundary and e.verts[0] in mouth_verts and e.verts[1] in mouth_verts]
assert len(mouth_boundary) == 2 * (len(CREASE_CHAIN) - 1), f"unexpected mouth boundary {len(mouth_boundary)}"


def extrude_ring(edges, side_of, depth, spread, narrow):
    """Extrude boundary edges into the head (+Y); returns (new_verts, new_faces, side map)."""
    out = bmesh.ops.extrude_edge_only(bm, edges=edges)
    new_verts = [g for g in out["geom"] if isinstance(g, bmesh.types.BMVert)]
    new_faces = [g for g in out["geom"] if isinstance(g, bmesh.types.BMFace)]
    sides = {}
    for nv in new_verts:
        src = next(e.other_vert(nv) for e in nv.link_edges if e.other_vert(nv) in side_of)
        side = side_of[src]
        nv.co = Vector((src.co.x * narrow, src.co.y + depth, src.co.z + spread * side))
        sides[nv] = side
    return new_verts, new_faces, sides


side_of = {v: 1 for v in upper}
side_of.update({v: -1 for v in lower})
side_of.update({v: 0 for v in corners})
ring1, faces1, side1 = extrude_ring(mouth_boundary, side_of, 0.03, 0.006, 0.92)
ring1_edges = [e for e in bm.edges if e.is_boundary and e.verts[0] in side1 and e.verts[1] in side1]
ring2, faces2, side2 = extrude_ring(ring1_edges, side1, 0.04, 0.010, 0.88)
ring2_edges = [e for e in bm.edges if e.is_boundary and e.verts[0] in side2 and e.verts[1] in side2]
cap = bmesh.ops.holes_fill(bm, edges=ring2_edges, sides=0)["faces"]
cap_tris = bmesh.ops.triangulate(bm, faces=cap, quad_method="BEAUTY", ngon_method="BEAUTY")["faces"]
cavity_faces = set(faces1) | set(faces2) | set(cap_tris)
ring1_set, ring2_set = set(ring1), set(ring2)
for f in cavity_faces:
    f.smooth = True
    for loop in f.loops:
        depth = "mid" if loop.vert in ring1_set else ("deep" if loop.vert in ring2_set else "lip")
        loop[uv_layer].uv = (CAVITY_U[depth], CAVITY_UV[1])
bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])

# Upper teeth (6B.8): a curved strip just behind the lip seam, following the crease. Hidden behind the
# closed lips; shows when the jaw drops or the upper lip lifts. Skinned to Head only, never morphed.
xs_c = [q[0] for q in crease_pts]
zs_c = [q[1] for q in crease_pts]
ys_c = [q[2] for q in crease_pts]
teeth_cols = []
for x in np.linspace(-0.072, 0.072, 13):
    y = float(np.interp(x, xs_c, ys_c)) + 0.014
    zc = float(np.interp(x, xs_c, zs_c))
    lift = 0.008 * (x / 0.072) ** 2                     # bottom edge rises toward the sides (arch)
    teeth_cols.append((bm.verts.new((x, y, zc + 0.022)), bm.verts.new((x, y, zc - 0.010 + lift))))
teeth_faces = []
for (t0, b0), (t1, b1) in zip(teeth_cols, teeth_cols[1:]):
    f = bm.faces.new((b0, b1, t1, t0))
    f.normal_update()
    if f.normal.y > 0:                                   # face the viewer (-Y)
        f.normal_flip()
    f.smooth = True
    for loop in f.loops:
        loop[uv_layer].uv = TEETH_UV
    teeth_faces.append(f)
teeth_verts = [v for col in teeth_cols for v in col]

cavity_side = {**side1, **side2}                       # +1 upper, -1 lower, 0 corner
bm.verts.index_update()
upper_idx = {v.index for v in upper}
lower_idx = {v.index for v in lower}
corner_idx = {v.index for v in corners}
cavity_idx = {v.index: s for v, s in cavity_side.items()}
teeth_idx = {v.index for v in teeth_verts}
bm.to_mesh(me)
bm.free()
me.update()
print(f"MOUTH split={len(upper)}+{len(lower)} cavity_verts={len(cavity_idx)} cavity_faces={len(cavity_faces)} "
      f"teeth_verts={len(teeth_idx)}")

# -------------------------------------------------------------------------- per-vertex weights
co = [v.co.copy() for v in me.vertices]


def jaw_weight(i, p):
    if i in teeth_idx:
        return 0.0
    if i in upper_idx:
        return 0.0
    if i in lower_idx:
        return 1.0
    if i in corner_idx:
        return 0.5
    if i in cavity_idx:
        return {1: 0.0, -1: 1.0, 0: 0.5}[cavity_idx[i]]
    if abs(p.x) < LIP_ZONE_X and p.y < LIP_ZONE_Y:
        below = crease_z(p.x) - p.z
        band = 0.01
    else:
        cy, cz = MOUTH_CORNER_YZ
        hy, hz = JAW_HINGE
        z_line = cz + (p.y - cy) * (hz - cz) / (hy - cy)
        below = z_line - p.z
        band = 0.035
    w = smoothstep(-band, band, below)
    w *= 1.0 - smoothstep(-0.13, -0.05, p.y)              # nothing behind the hinge
    w *= smoothstep(-0.36, -0.31, p.z)                     # nothing below the chin (neck)
    return w


jaw_w = [jaw_weight(i, p) for i, p in enumerate(co)]


def rotate_about_hinge(p, angle):
    hy, hz = JAW_HINGE
    dy, dz = p.y - hy, p.z - hz
    c, s = math.cos(angle), math.sin(angle)
    return Vector((p.x, hy + dy * c - dz * s, hz + dy * s + dz * c))


theta = math.radians(JAW_OPEN_DEG)
jaw_open = [rotate_about_hinge(p, theta * w) if w > 0 else p.copy() for p, w in zip(co, jaw_w)]


def lip_weight(i, p):
    """Lower-lip region that mouthClose pulls back up (ARKit: lips closed while the jaw is open)."""
    if i in teeth_idx:
        return 0.0
    if i in lower_idx or i in corner_idx:
        return jaw_w[i]
    if i in cavity_idx:
        return 1.0 if cavity_idx[i] == -1 else (0.5 if cavity_idx[i] == 0 else 0.0)
    if abs(p.x) > LIP_ZONE_X + 0.03 or p.y > LIP_ZONE_Y + 0.02:
        return 0.0
    depth = crease_z(p.x) - p.z
    if depth < 0:
        return 0.0
    side = 1.0 - smoothstep(LIP_ZONE_X - 0.02, LIP_ZONE_X + 0.03, abs(p.x))
    return jaw_w[i] * (1.0 - smoothstep(0.02, 0.05, depth)) * side


lip_w = [lip_weight(i, p) for i, p in enumerate(co)]
mouth_close = [p + (p - jo) * lw for p, jo, lw in zip(co, jaw_open, lip_w)]  # minus jawOpen delta

# Eyes: vertices whose base color is the cyan light, on the front of the face.
uvs = np.zeros((len(me.vertices), 2), dtype=np.float32)
for loop in me.loops:
    uvs[loop.vertex_index] = me.uv_layers.active.data[loop.index].uv
rgb = base_px[np.clip((uvs[:, 1] * H).astype(int), 0, H - 1), np.clip((uvs[:, 0] * W).astype(int), 0, W - 1), :3]
is_cyan = (rgb[:, 2] > 0.45) & (rgb[:, 1] > 0.35) & (rgb[:, 0] < 0.5 * rgb[:, 2])
blink = {}
# Each painted eye spans only a few quads, so the cyan vertices give the centre but not the size.
# Size is measured from the front render: about 0.12 wide and 0.07 tall, padded slightly.
EYE_RADIUS = (0.065, 0.045)
centres = {}
for name, sign in (("eyeBlinkLeft", 1), ("eyeBlinkRight", -1)):
    # ARKit "Left" is the character's left, which faces the viewer's right: +X here (face looks -Y).
    idx = [i for i, p in enumerate(co) if is_cyan[i] and p.y < -0.25 and p.z > 0.15 and p.x * sign > 0.05]
    if len(idx) >= 3:
        pts = np.array([[co[i].x, co[i].z] for i in idx])
        centres[name] = (pts[:, 0].mean(), pts[:, 1].mean(), len(idx))
for name, other in (("eyeBlinkLeft", "eyeBlinkRight"), ("eyeBlinkRight", "eyeBlinkLeft")):
    if name not in centres:
        assert other in centres, "could not find either eye from the cyan texture"
        ox, oz, _ = centres[other]
        centres[name] = (-ox, oz, 0)                       # mirror the other eye (mesh is symmetric)
for name in ("eyeBlinkLeft", "eyeBlinkRight"):
    cx, cz, n = centres[name]
    rx, rz = EYE_RADIUS
    print(f"EYE {name} cyan_verts={n}{' (mirrored)' if n == 0 else ''} centre=({cx:+.3f}, {cz:+.3f})")
    shape = []
    for p in co:
        r = math.hypot((p.x - cx) / rx, (p.z - cz) / rz)
        f = (1.0 - smoothstep(1.0, 1.9, r)) * (1.0 if p.y < -0.2 else 0.0)
        shape.append(Vector((p.x, p.y, cz + (p.z - cz) * (1.0 - 0.92 * f))))
    blink[name] = shape

# ------------------------------------------------------------------- Phase B mouth shapes (6B)
# Smooth masks around the lip crease. Character left = +X (the face looks toward -Y).
MOUTH_CZ = crease_z(0.0)


def lip_masks(i, p):
    """(lips L, upper U, near-crease N) for vertex i; all 0 for teeth."""
    if i in teeth_idx:
        return 0.0, 0.0, 0.0
    cz = crease_z(p.x)
    r = math.hypot(p.x / 0.15, (p.z - MOUTH_CZ) / 0.075)
    front = 1.0 if i in cavity_idx else smoothstep(-0.30, -0.38, p.y)
    lips = (1.0 - smoothstep(0.55, 1.0, r)) * front
    if i in upper_idx:
        up = 1.0
    elif i in lower_idx:
        up = 0.0
    elif i in corner_idx:
        up = 0.5
    elif i in cavity_idx:
        up = {1: 1.0, -1: 0.0, 0: 0.5}[cavity_idx[i]]
    else:
        up = smoothstep(-0.006, 0.006, p.z - cz)
    near = 1.0 - smoothstep(0.0, 0.035, abs(p.z - cz))
    return lips, up, near


def side_left(p):
    return smoothstep(-0.03, 0.06, p.x)


def side_right(p):
    return smoothstep(0.03, -0.06, p.x)


def corner(p, sign):
    return smoothstep(0.02, 0.10, sign * p.x)


def make_shape(delta_fn):
    out = []
    for i, p in enumerate(co):
        d = delta_fn(i, p, *lip_masks(i, p))
        out.append(p + Vector(d) if d is not None else p.copy())
    return out


def shrug_lower(i, p, L, U, N):
    if i in teeth_idx:
        return None
    r = math.hypot(p.x / 0.15, (p.z - (MOUTH_CZ - 0.06)) / 0.11)
    w = (1.0 - smoothstep(0.55, 1.0, r)) * smoothstep(-0.30, -0.38, p.y) * (1.0 - U)
    w *= smoothstep(0.005, 0.03, crease_z(p.x) - p.z)    # keep the seam itself still (no lip overlap)
    return (0.0, -0.006 * w, 0.010 * w)


phase_b = {
    # O shape: lips flare forward, corners narrow, seam opens.
    "mouthFunnel": lambda i, p, L, U, N: (-0.22 * p.x * L, -0.014 * L, (0.010 * U - 0.012 * (1 - U)) * L),
    # Kiss: lips pushed forward and pursed, seam stays closed.
    "mouthPucker": lambda i, p, L, U, N: (-0.38 * p.x * L, -0.022 * L, (crease_z(p.x) - p.z) * 0.25 * L),
    "mouthSmileLeft": lambda i, p, L, U, N: tuple(c * L * corner(p, 1) for c in (0.016, 0.012, 0.022)),
    "mouthSmileRight": lambda i, p, L, U, N: tuple(c * L * corner(p, -1) for c in (-0.016, 0.012, 0.022)),
    "mouthStretchLeft": lambda i, p, L, U, N: tuple(c * L * corner(p, 1) for c in (0.022, 0.006, -0.008)),
    "mouthStretchRight": lambda i, p, L, U, N: tuple(c * L * corner(p, -1) for c in (-0.022, 0.006, -0.008)),
    # Lower lip tucks in behind the upper lip.
    "mouthRollLower": lambda i, p, L, U, N: (0.0, 0.012 * L * (1 - U) * N, 0.004 * L * (1 - U) * N),
    # Upper lip lifts on one side (shows the teeth).
    "mouthUpperUpLeft": lambda i, p, L, U, N: (0.0, -0.002 * L * U * N * side_left(p), 0.014 * L * U * N * side_left(p)),
    "mouthUpperUpRight": lambda i, p, L, U, N: (0.0, -0.002 * L * U * N * side_right(p), 0.014 * L * U * N * side_right(p)),
    # Lips press together and tighten toward the seam.
    "mouthPressLeft": lambda i, p, L, U, N: (0.0, 0.004 * L * N * side_left(p), (crease_z(p.x) - p.z) * 0.35 * L * N * side_left(p)),
    "mouthPressRight": lambda i, p, L, U, N: (0.0, 0.004 * L * N * side_right(p), (crease_z(p.x) - p.z) * 0.35 * L * N * side_right(p)),
    "mouthShrugLower": shrug_lower,
}
phase_b_shapes = {name: make_shape(fn) for name, fn in phase_b.items()}
for name, shape in phase_b_shapes.items():
    moved = sum((a - b).length > 1e-5 for a, b in zip(shape, co))
    assert moved > 0, f"{name} moves no vertices"
    assert not any((shape[i] - co[i]).length > 1e-7 for i in teeth_idx), f"{name} moves the teeth"
    print(f"SHAPE {name}: {moved} vertices, max {max((a - b).length for a, b in zip(shape, co)):.4f}")

# ------------------------------------------------------------------------------------ shape keys
obj.shape_key_add(name="Basis", from_mix=False)
for name, shape in (("jawOpen", jaw_open), ("mouthClose", mouth_close),
                    ("eyeBlinkLeft", blink["eyeBlinkLeft"]), ("eyeBlinkRight", blink["eyeBlinkRight"]),
                    *phase_b_shapes.items()):
    kb = obj.shape_key_add(name=name, from_mix=False)
    kb.data.foreach_set("co", np.array([c[:] for c in shape], dtype=np.float32).ravel())
    kb.slider_min, kb.slider_max = 0.0, 1.0
    kb.value = 0.0                     # exported as the mesh's default morph weight: must be 0

# -------------------------------------------------------------------------------------- armature
band = [p for p in co if -0.5 < p.z < -0.4 and abs(p.x) < 0.3]
neck_y = (min(p.y for p in band) + max(p.y for p in band)) / 2
top = [p for p in co if -0.22 < p.z < -0.12 and abs(p.x) < 0.3 and p.y > -0.15]
pivot_y = (min(p.y for p in top) + max(p.y for p in top)) / 2
print(f"NECK centre y={neck_y:+.3f} head pivot y={pivot_y:+.3f}")

arm_data = bpy.data.armatures.new("Skeleton")
arm = bpy.data.objects.new("Skeleton", arm_data)
bpy.context.scene.collection.objects.link(arm)
bpy.context.view_layer.objects.active = arm
for o in bpy.context.view_layer.objects:
    o.select_set(o == arm)
bpy.ops.object.mode_set(mode="EDIT")
bones = {}
for name, head, tail, parent in (
        ("Chest_Anchor", (0, neck_y, CHEST_ROOT_Z), (0, neck_y, NECK_BASE_Z), None),
        ("Neck", (0, neck_y, NECK_BASE_Z), (0, pivot_y, HEAD_PIVOT_Z), "Chest_Anchor"),
        ("Head", (0, pivot_y, HEAD_PIVOT_Z), (0, pivot_y, HEAD_TOP_Z), "Neck")):
    b = arm_data.edit_bones.new(name)
    b.head, b.tail, b.roll = Vector(head), Vector(tail), 0.0
    if parent:
        b.parent = bones[parent]
        b.use_connect = True
    bones[name] = b
bpy.ops.object.mode_set(mode="OBJECT")

ay, az = HEAD_BOUNDARY_A
by_, bz = HEAD_BOUNDARY_B
groups = {n: obj.vertex_groups.new(name=n) for n in ("Chest_Anchor", "Neck", "Head")}
for i, p in enumerate(co):
    z_b = az + (p.y - ay) * (bz - az) / (by_ - ay)
    head = smoothstep(z_b - 0.10, z_b + 0.02, p.z)
    chest = 1.0 - smoothstep(NECK_BASE_Z - 0.04, NECK_BASE_Z + 0.10, p.z)
    if i in cavity_idx or i in teeth_idx or jaw_w[i] > 0:
        head, chest = 1.0, 0.0
    neck = max(0.0, 1.0 - head - chest)
    total = head + chest + neck
    for n, w in (("Chest_Anchor", chest), ("Neck", neck), ("Head", head)):
        if w / total > 1e-4:
            groups[n].add([i], w / total, "REPLACE")

obj.parent = arm
mod = obj.modifiers.new("Armature", "ARMATURE")
mod.object = arm

# ----------------------------------------------------------------------------------------- export
glb = os.path.join(out_dir, "cyborg_avatar_rigged.glb")
for o in bpy.context.view_layer.objects:
    o.select_set(o in (obj, arm))
bpy.ops.export_scene.gltf(
    filepath=glb, export_format="GLB", use_selection=True,
    export_skins=True, export_morph=True, export_morph_normal=True, export_morph_tangent=False,
    export_apply=False, export_animations=False, export_yup=True,
    export_texcoords=True, export_normals=True, export_materials="EXPORT", export_image_format="AUTO",
)
bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(os.path.join(out_dir, "cyborg_avatar_rigged.blend")))
bpy.ops.file.make_paths_relative()
bpy.ops.wm.save_mainfile(compress=True)
print("EXPORTED", glb)
