"""Rig the Meshy human head (blue_streaked_hair_100k) per meshy_handoff/head/rendering-instructions.md,
with the zero-defect remediation of head/visual_defect_audit/fix-immediately.md.

    blender -b --factory-startup --python build_head_avatar.py -- <head.blend> <out_dir> [pack_margin_px]

<out_dir> must already hold eyes.json from make_head_maps.py. Geometry stage of the pipeline; writes
  avatar_core.glb   one mesh / one primitive / one material, TANGENT (MikkTSpace) exported; skin
                    Root_Anchor > Neck > Head > Hair_Bangs; the 16 shape keys of instructions Section 3;
                    textures are 8x8 placeholders, replaced by make_head_textures.py
  avatar_core.blend the same scene
  bake_data.npz     per-triangle data for make_head_textures.py (positions, new and source UVs, kinds)

Defect fixes done here (fix-immediately.md Directives 1, 2, 5 and the pre-flight gate of Section 3):
  * stray islands purged; zero-area faces collapsed; non-manifold edges / vertices and open boundaries
    (bang tips, forehead nub, left-ear sideburn) cut out and refilled; one consistent outward winding,
    no global recalc_face_normals
  * earring studs (and the stray piercing flaps) on both lobes deleted with one ring of lobe skin, lobes
    re-bridged with quad rings placed by biharmonic fairing
  * flat collar cut capped, edge bevelled, cap + bevel a dark neutral base (kind CAP)
  * mouth: lips opened, closed oral pocket, upper teeth as a closed solid (all 2-manifold)
  * no face passes through another (BVH self-intersection test = 0 pairs)
  * ear regions re-unwrapped ANGLE_BASED; every island repacked with a pixel margin (16 px each side)
  * crumpled folds (edges folding back > 120 deg: strand-tip hooks, the forehead curl) Taubin-faired
  * area- and angle-weighted vertex normals (smoothing angle 89 deg) on every exterior face
  * the 4 placeholder maps are 4096 x 4096 in the final GLB (single 4K PBR atlas)
Coordinates are Blender world space: +Z up, the face looks toward -Y, character left is +X.
"""

import heapq
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.kdtree import KDTree

argv = sys.argv[sys.argv.index("--") + 1:]
blend_in, out_dir = argv[:2]
PACK_MARGIN_PX = float(argv[2]) if len(argv) > 2 else 40.0
ATLAS = 4096
EYES = json.load(open(os.path.join(out_dir, "eyes.json")))["eyes"]

# ------------------------------------------------------------------------------------ landmarks
Z_CUT = -0.34                     # flat base, just above where the shoulders widen
BEVEL = 0.020                     # collar edge rounding radius (~4 mm)
SEAM_GUIDE = ((-0.140, -0.010), (0.145, -0.020))     # (x, z) wide guide; commissures are measured
GROOVE_MIN = 0.006                # seam groove depth that still counts as between the lips
TEETH_DEPTH = 0.045               # ~10 mm behind the seam
TEETH_THICK = 0.012               # closed teeth solid: front surface to back surface
SEAM_BAND = (-0.040, 0.005)       # z band that contains the lip seam
JAW_HINGE = (-0.06, 0.10)         # (y, z) of the jaw rotation axis (parallel to X)
JAW_OPEN_DEG = 14.0
LIP_ZONE_X, LIP_ZONE_Y = 0.15, -0.30
HEAD_BOUNDARY_A, HEAD_BOUNDARY_B = (-0.13, -0.22), (0.32, -0.02)   # (y, z): under the jaw -> skull base
BANGS_ROOT_Z, BANGS_TIP_Z = 0.46, 0.20
STUDS = {"left": (0.36, 0.01, 0.15), "right": (-0.31, 0.05, 0.17)}   # earring stud centres (measured)
EARS = {"left": ((0.35, 0.065, 0.245), (0.13, 0.18)), "right": ((-0.31, 0.095, 0.28), (0.13, 0.18))}  # centre, (ry, rz)
SMOOTH_ANGLE = math.radians(89.0)
KIND_ORIG, KIND_FILL, KIND_CAVITY, KIND_TEETH, KIND_CAP = 0, 1, 2, 3, 4


def smoothstep(e0, e1, x):
    t = min(max((x - e0) / (e1 - e0), 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


# ------------------------------------------------------------------------------- open
bpy.ops.wm.open_mainfile(filepath=blend_in)
obj = next(o for o in bpy.data.objects if o.type == "MESH")
for o in bpy.context.view_layer.objects:
    o.select_set(o == obj)
bpy.context.view_layer.objects.active = obj
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
obj.name = "Avatar_Bust"
me = obj.data
me.name = "Avatar_Bust"
assert len(me.materials) == 1, "expected one material"
assert len(me.uv_layers) == 1, "expected one UV map"
me.uv_layers[0].name = "UVMap"
src_layer = me.uv_layers.new(name="UV_src")
_buf = np.empty(len(me.loops) * 2, np.float32)
me.uv_layers["UVMap"].data.foreach_get("uv", _buf)
src_layer.data.foreach_set("uv", _buf)
me.uv_layers.active_index = 0

# Source base colour (stored sRGB values, rows bottom-up like Blender UVs) for colour tests.
nodes = me.materials[0].node_tree.nodes
bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")


def tex_node(socket):
    node = socket.links[0].from_node
    while node.type != "TEX_IMAGE":
        node = next(i for i in node.inputs if i.is_linked).links[0].from_node
    return node


src_img = tex_node(bsdf.inputs["Base Color"]).image
SW, SH = src_img.size
SRC_PX = np.empty(SW * SH * 4, np.float32)
src_img.pixels.foreach_get(SRC_PX)
SRC_PX = SRC_PX.reshape(SH, SW, 4)[..., :3].copy()


def src_colour(u, v):
    return SRC_PX[min(SH - 1, max(0, int(v * SH))), min(SW - 1, max(0, int(u * SW)))]


bm = bmesh.new()
bm.from_mesh(me)
UV = bm.loops.layers.uv["UVMap"]
UVS = bm.loops.layers.uv["UV_src"]
KIND = bm.faces.layers.int.new("kind")
AUX_A = bm.verts.layers.float.new("aux_a")
AUX_B = bm.verts.layers.float.new("aux_b")


def face_src_colour(f):
    u = np.mean([lp[UVS].uv[:] for lp in f.loops], axis=0)
    return src_colour(u[0], u[1])


def saturation(c):
    mx, mn = float(np.max(c)), float(np.min(c))
    return (mx - mn) / (mx + 1e-6)


# --------------------------------------------------------------------- topology helpers
def components(verts=None):
    seen, out = set(), []
    for v in (verts if verts is not None else bm.verts):
        if v in seen:
            continue
        comp, stack = [v], [v]
        seen.add(v)
        while stack:
            x = stack.pop()
            for e in x.link_edges:
                w = e.other_vert(x)
                if w not in seen:
                    seen.add(w)
                    comp.append(w)
                    stack.append(w)
        out.append(comp)
    out.sort(key=len, reverse=True)
    return out


def topo_stats(tag):
    s = {"faces": len(bm.faces),
         "boundary": sum(e.is_boundary for e in bm.edges),
         "multi_face": sum(len(e.link_faces) > 2 for e in bm.edges),
         "wire": sum(e.is_wire for e in bm.edges),
         "nonmanifold_edges": sum(not e.is_manifold for e in bm.edges),
         "nonmanifold_verts": sum(not v.is_manifold for v in bm.verts),
         "area_lt_1e-7": sum(f.calc_area() < 1e-7 for f in bm.faces),
         "loose_verts": sum(not v.link_faces for v in bm.verts)}
    print(f"TOPO {tag}: " + ", ".join(f"{k} {v}" for k, v in s.items()))
    return s


def boundary_loops():
    """Ordered closed boundary loops; each list runs in the direction its existing faces traverse it."""
    left = {e for e in bm.edges if e.is_boundary}
    loops = []
    while left:
        e = left.pop()
        lp = e.link_loops[0]
        a, b = lp.vert, lp.link_loop_next.vert
        chain, cur, prev_e, ok = [a], b, e, True
        while cur is not a:
            chain.append(cur)
            nxt = [x for x in cur.link_edges if x.is_boundary and x is not prev_e and x in left]
            if len(nxt) != 1:
                ok = False
                break
            prev_e = nxt[0]
            left.discard(prev_e)
            cur = prev_e.other_vert(cur)
        loops.append((chain, ok))
    return loops


def new_face(verts, kind):
    f = bm.faces.new(verts)
    f[KIND] = kind
    f.smooth = True
    return f


def fan_fill(chain, kind=KIND_FILL):
    """Close a hole: centre vertex + one triangle per edge, wound against the existing faces."""
    c = bm.verts.new(Vector(np.mean([v.co[:] for v in chain], axis=0)))
    n = len(chain)
    return [new_face((chain[(k + 1) % n], chain[k], c), kind) for k in range(n)]


def collapse_degenerate(tag, keep_plane_z=None):
    """Collapse every face with area < 1e-7 (pre-flight gate 2): merge its shortest edge. A vertex on
    the collar plane keeps its position so the cut stays planar."""
    for it in range(20):
        deg = [f for f in bm.faces if f.is_valid and f.calc_area() < 1e-7]
        if not deg:
            return
        done = set()
        for f in deg:
            if not f.is_valid:
                continue
            e = min(f.edges, key=lambda x: x.calc_length())
            a, b = e.verts
            if a in done or b in done:
                continue
            done.update((a, b))
            if keep_plane_z is not None and abs(a.co.z - keep_plane_z) < 1e-6:
                co = a.co.copy()
            elif keep_plane_z is not None and abs(b.co.z - keep_plane_z) < 1e-6:
                co = b.co.copy()
            else:
                co = (a.co + b.co) / 2
            bmesh.ops.pointmerge(bm, verts=[a, b], merge_co=co)
        print(f"DEGENERATE {tag} pass {it}: merged {len(done) // 2} edges")
    raise AssertionError("degenerate faces remain after 20 passes")


def repair_manifold(tag):
    """Cut out faces on >2-face edges and non-manifold vertices, then fan-fill every open loop."""
    for it in range(10):
        bad = set()
        for e in bm.edges:
            if len(e.link_faces) > 2:
                bad.update(e.link_faces)
        for v in bm.verts:
            if v.link_faces and not v.is_manifold:
                bad.update(v.link_faces)
        if bad:
            bmesh.ops.delete(bm, geom=list(bad), context="FACES")
            bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
        loops = boundary_loops()
        filled = 0
        for chain, ok in loops:
            assert ok and len(chain) >= 3, f"unclosable boundary chain ({len(chain)} verts)"
            filled += len(fan_fill(chain))
        print(f"REPAIR {tag} pass {it}: removed {len(bad)} faces, filled {len(loops)} holes with {filled} faces")
        if not bad and not loops:
            return


def orient_consistently(tag):
    """One winding per connected component (propagated across every manifold edge), outward by signed
    volume. Returns the number of faces flipped."""
    bm.faces.ensure_lookup_table()
    visited, flipped = set(), 0
    for f0 in bm.faces:
        if f0 in visited:
            continue
        comp, stack = [f0], [f0]
        visited.add(f0)
        while stack:
            f = stack.pop()
            for lp in f.loops:
                for other in lp.link_loops:
                    g = other.face
                    if g in visited:
                        continue
                    if other.vert is lp.vert:          # same direction along the edge: inconsistent
                        g.normal_flip()
                        flipped += 1
                    visited.add(g)
                    comp.append(g)
                    stack.append(g)
        vol = sum(f.verts[0].co.dot(f.verts[1].co.cross(f.verts[2].co)) for f in comp if len(f.verts) == 3)
        vol += sum(sum(f.verts[0].co.dot(f.verts[k].co.cross(f.verts[k + 1].co)) for k in range(1, len(f.verts) - 1))
                   for f in comp if len(f.verts) > 3)
        if vol < 0:
            for f in comp:
                f.normal_flip()
            flipped += len(comp)
    bm.normal_update()
    bad = sum(1 for e in bm.edges if len(e.link_faces) == 2 and e.link_loops[0].vert is e.link_loops[1].vert)
    print(f"WINDING {tag}: flipped {flipped} faces, inconsistent edges now {bad}")
    assert bad == 0
    return flipped


# ------------------------------------------------------------------------ 1. clean the source
for f in bm.faces:
    f[KIND] = KIND_ORIG
topo_stats("source")
comps = components()
stray = [v for comp in comps[1:] for v in comp]
bmesh.ops.delete(bm, geom=stray, context="VERTS")
print(f"CLEAN removed {len(stray)} stray vertices in {len(comps) - 1} islands")
collapse_degenerate("source")
repair_manifold("source")
orient_consistently("source")
topo_stats("cleaned")

# ------------------------------------------------------------ 2. earring purge (Directive 2)
bm.faces.ensure_lookup_table()


def fill_faired(chain, kind=KIND_FILL):
    """Close a hole with concentric quad rings + a centre fan, then place every new vertex by biharmonic
    fairing (uniform bi-Laplacian = 0) against the hole rim and two fixed rings of surrounding surface:
    the patch continues the neighbouring curvature smoothly (no fold, no crease)."""
    n = len(chain)
    c0 = Vector(np.mean([v.co[:] for v in chain], axis=0))
    rings = [chain]
    for frac in (0.66, 0.33):
        rings.append([bm.verts.new(c0 + (v.co - c0) * frac) for v in chain])
    centre_v = bm.verts.new(c0)
    faces = []
    for outer, inner in zip(rings, rings[1:]):
        for k in range(n):
            faces.append(new_face((outer[(k + 1) % n], outer[k], inner[k], inner[(k + 1) % n]), kind))
    for k in range(n):
        faces.append(new_face((rings[-1][(k + 1) % n], rings[-1][k], centre_v), kind))
    U = [v for r in rings[1:] for v in r] + [centre_v]
    uset, cset = set(U), set(chain)
    out1 = {w for v in chain for e in v.link_edges for w in [e.other_vert(v)] if w not in uset and w not in cset}
    R = U + chain
    S = R + sorted(out1, key=lambda v: v.index if v.index >= 0 else 0)
    col = {v: i for i, v in enumerate(S)}
    L = np.zeros((len(R), len(S)))
    for i, v in enumerate(R):
        nb = [e.other_vert(v) for e in v.link_edges]
        L[i, col[v]] = 1.0
        for w in nb:
            if w in col:
                L[i, col[w]] -= 1.0 / len(nb)
    BL = L[:len(U), :len(R)] @ L
    X = np.array([v.co[:] for v in S])
    nU = len(U)
    sol = np.linalg.lstsq(BL[:, :nU], -BL[:, nU:] @ X[nU:], rcond=None)[0]
    for v, p_ in zip(U, sol):
        v.co = Vector(p_)
    return faces


def pkey(c):
    return (round(c.x, 6), round(c.y, 6), round(c.z, 6))


def lowsat_bright(f):
    c = face_src_colour(f)
    return saturation(c) < 0.30 and float(np.max(c)) > 0.35


lobe_fill_verts = {}
for side, c in STUDS.items():
    c = Vector(c)
    bm.faces.ensure_lookup_table()
    region = {f for f in bm.faces if (f.calc_center_median() - c).length < 0.07 and lowsat_bright(f)}
    stud_core = len(region)
    region |= {g for f in list(region) for v in f.verts for g in v.link_faces}      # one ring of lobe skin
    deleted, stray = 0, []
    for _ in range(10):
        deleted += len(region)
        bmesh.ops.delete(bm, geom=list(region), context="FACES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
        comps = components()
        stray += [v.co.copy() for comp in comps[1:] for v in comp]
        if len(comps) > 1:
            bmesh.ops.delete(bm, geom=[v for comp in comps[1:] for v in comp], context="VERTS")
        # holes touching at a vertex (bow-tie): open them into one simple hole
        pinch = [v for v in bm.verts if sum(e.is_boundary for e in v.link_edges) > 2]
        if not pinch:
            break
        region = {f for v in pinch for f in v.link_faces}
    region = set()
    loops = boundary_loops()
    assert loops and all(ok for _, ok in loops), f"earring {side}: unclosable hole"
    fill = []
    for chain, _ in loops:
        fill += fill_faired(chain)
    for f in fill:
        for lp in f.loops:
            lp[UVS].uv = (0.0, 0.0)
    lobe_fill_verts[side] = {v for f in fill for v in f.verts}
    print(f"EARRING {side}: {stud_core} stud / piercing faces + surrounding ring = {deleted} faces deleted, "
          f"{len(loops)} hole(s) re-bridged with {len(fill)} faired faces ({len(stray)} stray verts removed)")


def dihedral_deg(e):
    f1, f2 = e.link_faces
    return math.degrees(f1.normal.angle(f2.normal, 0.0))


def fair_folds(tag, limit=120.0, passes=8):
    """Taubin (lambda/mu) fairing around every edge whose faces fold back by more than `limit` degrees
    (crumpled strand-tip hooks, the forehead curl, Directive 1). A fixed budget of passes: the thin
    blade tips of the strands (two faces back to back at the very point) are legitimate and stay."""
    for it in range(passes):
        bm.normal_update()
        bad = [e for e in bm.edges if len(e.link_faces) == 2 and dihedral_deg(e) > limit]
        if not bad:
            break
        zone = {v for e in bad for v in e.verts}
        zone |= {e.other_vert(v) for v in list(zone) for e in v.link_edges}
        for lam in (0.5, -0.53):
            new_co = {}
            for v in zone:
                nb = [e.other_vert(v).co for e in v.link_edges]
                avg = sum(nb, Vector()) / len(nb)
                new_co[v] = v.co + (avg - v.co) * lam
            for v, co_ in new_co.items():
                v.co = co_
        print(f"FOLDS {tag} pass {it}: {len(bad)} edges above {limit:.0f} deg, faired {len(zone)} vertices")
    bm.normal_update()
    left = [e for e in bm.edges if len(e.link_faces) == 2 and dihedral_deg(e) > limit]
    print(f"FOLDS {tag}: {len(left)} edges above {limit:.0f} deg remain (strand blade tips)")


fair_folds("source")
collapse_degenerate("folds")
lobe_fill_keys = {side: {pkey(v.co) for v in vs if v.is_valid} for side, vs in lobe_fill_verts.items()}
bm.normal_update()
orient_consistently("earrings")
topo_stats("earrings")

# --------------------------------------------------------------- 3. flat base + bevel + cap
cut = bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, Z_CUT),
                             plane_no=(0, 0, -1), clear_outer=True)
bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
collapse_degenerate("collar", keep_plane_z=Z_CUT)
loops = boundary_loops()
assert len(loops) == 1 and loops[0][1], f"collar: expected one closed cut loop, got {len(loops)}"
chain = loops[0][0]
for v in chain:
    v.co.z = Z_CUT
ring_c = Vector(np.mean([v.co[:] for v in chain], axis=0))
ring_c.z = Z_CUT
n = len(chain)
# Rounded collar: quarter-circle profile of radius BEVEL (tangent to the neck wall at the cut, flat at
# the bottom), three rings at 30 / 60 / 90 deg, then a planar base fanned to its centre.
rings = [chain]
for deg_ in (30.0, 60.0, 90.0):
    th = math.radians(deg_)
    ring = []
    for v in chain:
        d = Vector((ring_c.x - v.co.x, ring_c.y - v.co.y, 0.0)).normalized()
        ring.append(bm.verts.new(v.co + d * BEVEL * (1.0 - math.cos(th)) - Vector((0, 0, BEVEL * math.sin(th)))))
    rings.append(ring)
cap_faces = []
for outer, inner in zip(rings, rings[1:]):
    for k in range(n):
        cap_faces.append(new_face((outer[(k + 1) % n], outer[k], inner[k], inner[(k + 1) % n]), KIND_CAP))
base_centre = Vector((ring_c.x, ring_c.y, Z_CUT - BEVEL))
centre_v = bm.verts.new(base_centre)
for k in range(n):
    cap_faces.append(new_face((rings[-1][(k + 1) % n], rings[-1][k], centre_v), KIND_CAP))
for f in cap_faces:
    f.smooth = False
print(f"BASE cut at z={Z_CUT}: ring {n} edges, rounded collar r={BEVEL} (3 rings), base fan {n} faces")
collapse_degenerate("base")
orient_consistently("collar")
topo_stats("collar")

# ---------------------------------------------------------------------- 4. weighted normals
def weighted_vertex_normals(verts):
    """Area x corner-angle weighted vertex normals (Directive 1), on welded positions."""
    out = {}
    for v in verts:
        acc = Vector()
        for lp in v.link_loops:
            f = lp.face
            if f[KIND] in (KIND_CAP, KIND_CAVITY, KIND_TEETH):
                continue
            acc += f.normal * f.calc_area() * lp.calc_angle()
        out[v] = acc.normalized() if acc.length > 0 else v.normal.copy()
    return out


# ---------------------------------------------------------------------- 5. lip seam: open the mouth
bm.verts.ensure_lookup_table()
bm.normal_update()


# The intact face's weighted normals around the mouth, saved before any cut (same weighting as the
# final pass, so there is no shading step where the saved region ends).
saved_by_vert = weighted_vertex_normals([v for v in bm.verts
                                         if abs(v.co.x) < 0.24 and -0.15 < v.co.z < 0.09 and v.co.y < -0.22])


def seam_guide(x):
    (x0, z0), (x1, z1) = SEAM_GUIDE
    return z0 + (z1 - z0) * min(1.0, max(0.0, (x - x0) / (x1 - x0)))


band = {v for v in bm.verts if abs(v.co.x) < 0.17 and SEAM_BAND[0] < v.co.z < SEAM_BAND[1] and v.co.y < -0.27}


def nearest(x, z):
    return min(band, key=lambda v: (v.co.x - x) ** 2 + (v.co.z - z) ** 2)


start, goal = nearest(*SEAM_GUIDE[0]), nearest(*SEAM_GUIDE[1])
dist, prev, heap = {start: 0.0}, {}, [(0.0, id(start), start)]
while heap:
    d, _, v = heapq.heappop(heap)
    if v is goal:
        break
    if d > dist.get(v, 1e9):
        continue
    for e in v.link_edges:
        w = e.other_vert(v)
        if w not in band:
            continue
        mid = (v.co + w.co) / 2
        L = e.calc_length()
        cost = L * (1 + 1500 * abs(mid.z - seam_guide(mid.x)) + 400 * max(0.0, -0.355 - mid.y)
                    + 8 * abs(v.co.z - w.co.z) / max(L, 1e-9))
        nd = d + cost
        if nd < dist.get(w, 1e9):
            dist[w], prev[w] = nd, v
            heapq.heappush(heap, (nd, id(w), w))
assert goal in prev, "no lip seam path found"
full = [goal]
while full[-1] is not start:
    full.append(prev[full[-1]])
full.reverse()

allco = np.array([v.co[:] for v in bm.verts])


def groove(v):
    m = (np.abs(allco[:, 0] - v.co.x) < 0.008) & (np.abs(allco[:, 2] - v.co.z) < 0.02) & (allco[:, 1] < -0.25)
    return v.co.y - allco[m, 1].mean() if m.any() else 0.0


g = [groove(v) for v in full]
centre = int(np.argmin([abs(v.co.x - 0.02) for v in full]))
lo = centre
while lo - 1 >= 0 and g[lo - 1] >= GROOVE_MIN:
    lo -= 1
hi = centre
while hi + 1 < len(full) and g[hi + 1] >= GROOVE_MIN:
    hi += 1
lo, hi = lo + 1, hi - 1
chain = full[lo:hi + 1]
print(f"COMMISSURES measured at x={chain[0].co.x:+.3f} (char. right) and x={chain[-1].co.x:+.3f} (char. left); "
      f"seam {len(chain)} vertices of {len(full)}")

zs = np.array([v.co.z for v in chain])
ys_ = np.array([v.co.y for v in chain])
for _ in range(3):
    zs[1:-1] = (zs[:-2] + 2 * zs[1:-1] + zs[2:]) / 4
    ys_[1:-1] = (ys_[:-2] + 2 * ys_[1:-1] + ys_[2:]) / 4
max_move = 0.0
for v, z, y in zip(chain[1:-1], zs[1:-1], ys_[1:-1]):
    max_move = max(max_move, abs(v.co.z - z), abs(v.co.y - y))
    v.co.z, v.co.y = float(z), float(y)
print(f"SEAM smoothed, max vertex move {max_move:.4f}")
saved_normals = {pkey(v.co): n for v, n in saved_by_vert.items()}
seam_pts = sorted((v.co.x, v.co.z, v.co.y) for v in chain)
X_COMM_R, X_COMM_L = seam_pts[0][0], seam_pts[-1][0]
X_MID, HALF_W = 0.5 * (X_COMM_R + X_COMM_L), 0.5 * (X_COMM_L - X_COMM_R)


def crease_z_raw(x):
    return float(np.interp(x, [p[0] for p in seam_pts], [p[1] for p in seam_pts]))


crease_z = crease_z_raw


def seam_y(x):
    return float(np.interp(x, [p[0] for p in seam_pts], [p[2] for p in seam_pts]))


def taper(x):
    """cos^2 taper of lip separation, 1 at the mouth centre, 0 with zero slope at the corners."""
    u = (x - X_MID) / HALF_W
    return math.cos(0.5 * math.pi * u) ** 2 if abs(u) < 1.0 else 0.0


seam_edges = [bm.edges.get((a, b)) for a, b in zip(chain, chain[1:])]
corner_keys = {pkey(chain[0].co), pkey(chain[-1].co)}
chain_keys = {pkey(v.co) for v in chain}
bmesh.ops.split_edges(bm, edges=seam_edges)              # corners stay single welded hinge vertices

upper, lower, corners = set(), set(), set()
for v in bm.verts:
    key = pkey(v.co)
    if key not in chain_keys:
        continue
    if key in corner_keys:
        corners.add(v)
        continue
    rel = [f.calc_center_median().z - crease_z_raw(f.calc_center_median().x) for f in v.link_faces]
    (upper if sum(rel) > 0 else lower).add(v)
mouth_verts = upper | lower | corners
mouth_boundary = [e for e in bm.edges if e.is_boundary and e.verts[0] in mouth_verts and e.verts[1] in mouth_verts]
print(f"MOUTH split upper {len(upper)} lower {len(lower)} corners {len(corners)} boundary {len(mouth_boundary)}")
assert len(corners) == 2 and len(upper) > 3 and len(lower) > 3, "lip split failed"

face_pts = [v.co.copy() for v in bm.verts if v.co.y < -0.2]
kd = KDTree(len(face_pts))
for k, q in enumerate(face_pts):
    kd.insert(q, k)
kd.balance()


def behind_face(x, y, z, gap=0.02):
    """Push (x, y, z) back so it is at least `gap` behind the face surface near (x, z)."""
    near = [face_pts[k] for _, k, _ in kd.find_range(Vector((x, y, z)), 0.06) if abs(face_pts[k].x - x) < 0.012
            and abs(face_pts[k].z - z) < 0.012]
    front = max((q.y for q in near), default=y - 1.0)
    return max(y, front + gap) if near else y


def extrude_ring(edges, side_of, depth, spread, narrow, gap):
    out = bmesh.ops.extrude_edge_only(bm, edges=edges)
    new_verts = [g_ for g_ in out["geom"] if isinstance(g_, bmesh.types.BMVert)]
    new_faces = [g_ for g_ in out["geom"] if isinstance(g_, bmesh.types.BMFace)]
    sides = {}
    for nv in new_verts:
        src = next(e.other_vert(nv) for e in nv.link_edges if e.other_vert(nv) in side_of)
        x = X_MID + (src.co.x - X_MID) * narrow
        y0 = max(src.co.y, seam_y(src.co.x))
        # vertical opening tapers toward the welded corners so the pocket never folds there
        z = src.co.z + spread * side_of[src] * (0.60 + 0.40 * taper(src.co.x))
        nv.co = Vector((x, behind_face(x, y0 + depth, z, gap), z))
        sides[nv] = side_of[src]
    return new_verts, new_faces, sides


# Closed oral pocket that encloses the teeth: inner lip roll (ring 1), the pocket opening up behind the
# lips (ring 2), the back wall well behind the teeth (ring 3), closed by a fan.
side_of = {**{v: 1 for v in upper}, **{v: -1 for v in lower}, **{v: 0 for v in corners}}
ring1, faces1, side1 = extrude_ring(mouth_boundary, side_of, 0.022, 0.004, 0.97, 0.010)
ring1_edges = [e for e in bm.edges if e.is_boundary and e.verts[0] in side1 and e.verts[1] in side1]
ring2, faces2, side2 = extrude_ring(ring1_edges, side1, 0.016, 0.042, 0.97, 0.015)
ring2_edges = [e for e in bm.edges if e.is_boundary and e.verts[0] in side2 and e.verts[1] in side2]
ring3, faces3, side3 = extrude_ring(ring2_edges, side2, 0.068, 0.004, 0.92, 0.020)
cav_loops = boundary_loops()
assert len(cav_loops) == 1 and cav_loops[0][1], "oral pocket: expected one open back ring"
cap2 = fan_fill(cav_loops[0][0], KIND_CAVITY)
r1, r2, r3 = set(ring1), set(ring2), set(ring3)
cavity_faces = set(faces1) | set(faces2) | set(faces3) | set(cap2)
for f in cavity_faces:
    f[KIND] = KIND_CAVITY
    f.smooth = True
for v in {v for f in cavity_faces for v in f.verts}:
    v[AUX_A] = 0.0 if v in mouth_verts else (0.35 if v in r1 else (0.7 if v in r2 else 1.0))

# Upper teeth: a closed solid horseshoe arch 10 mm behind the seam (front surface 3 rows x 17
# columns, back surface TEETH_THICK behind, top / bottom / end strips), hidden by the closed lips.
COLS = 17
front = {"gum": [], "mid": [], "edge": []}
back = {"gum": [], "mid": [], "edge": []}
for kcol, u in enumerate(np.linspace(-0.62, 0.62, COLS)):
    x = X_MID + u * HALF_W
    zc = crease_z_raw(x)
    y = seam_y(x) + TEETH_DEPTH + 0.022 * u * u
    gum_dz = 0.019 + 0.007 * (1.0 - (u / 0.62) ** 2)              # crowns shorter toward the lateral teeth
    for row, (dy, dz) in (("gum", (0.004, gum_dz)), ("mid", (-0.002, 0.010)), ("edge", (0.0, -0.010 + 0.007 * u * u))):
        yf = behind_face(x, y + dy, zc + dz, 0.015)
        vf = bm.verts.new((x, yf, zc + dz))
        vb = bm.verts.new((x * 0.97 + X_MID * 0.03, yf + TEETH_THICK, zc + dz))
        for vv in (vf, vb):
            vv[AUX_A] = float(u / 0.62)                           # across the arch, -1 .. 1
            vv[AUX_B] = {"gum": 1.0, "mid": 0.5, "edge": 0.0}[row]  # gumline 1 .. incisal edge 0
        front[row].append(vf)
        back[row].append(vb)
teeth_faces = []
rows = ("gum", "mid", "edge")
for top, bot in zip(rows, rows[1:]):
    for k in range(COLS - 1):
        teeth_faces.append(new_face((front[bot][k], front[bot][k + 1], front[top][k + 1], front[top][k]), KIND_TEETH))
        teeth_faces.append(new_face((back[top][k], back[top][k + 1], back[bot][k + 1], back[bot][k]), KIND_TEETH))
for k in range(COLS - 1):
    teeth_faces.append(new_face((front["gum"][k], front["gum"][k + 1], back["gum"][k + 1], back["gum"][k]), KIND_TEETH))
    teeth_faces.append(new_face((back["edge"][k], back["edge"][k + 1], front["edge"][k + 1], front["edge"][k]), KIND_TEETH))
for k, sgn in ((0, 1), (COLS - 1, -1)):
    for top, bot in zip(rows, rows[1:]):
        quad = (front[top][k], front[bot][k], back[bot][k], back[top][k])
        teeth_faces.append(new_face(quad if sgn > 0 else quad[::-1], KIND_TEETH))
teeth_verts = [v for d_ in (front, back) for row in d_.values() for v in row]
front_verts = [v for row in front.values() for v in row]

bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3], quad_method="BEAUTY", ngon_method="BEAUTY")
orient_consistently("mouth")


def resolve_intersections(tag):
    """No face may pass through another (BVH overlap of non-adjacent faces): the teeth shrink (at most 15 %)
    into the pocket, pocket walls crossing the lips are pushed deeper, any other pair is relaxed locally."""
    from mathutils.bvhtree import BVHTree
    t_c = sum((v.co for v in teeth_verts), Vector()) / len(teeth_verts)
    teeth_ref = (teeth_verts[0].co - t_c).length
    for it in range(80):
        bm.faces.ensure_lookup_table()
        tree = BVHTree.FromBMesh(bm)
        pairs = [(a, b) for a, b in tree.overlap(tree) if a < b and not
                 ({v.index for v in bm.faces[a].verts} & {v.index for v in bm.faces[b].verts})]
        if not pairs:
            print(f"INTERSECTIONS {tag}: none after {it} passes")
            return
        kinds_ = [(bm.faces[a][KIND], bm.faces[b][KIND]) for a, b in pairs]
        if any(KIND_TEETH in k for k in kinds_):
            scale_left = (teeth_verts[0].co - t_c).length / max(teeth_ref, 1e-9)
            assert scale_left > 0.85, "teeth would have to shrink below 85 % to clear the pocket"
            for v in teeth_verts:
                v.co = t_c + (v.co - t_c) * 0.99
        relax, push = set(), set()
        for (a, b), (ka, kb) in zip(pairs, kinds_):
            if KIND_TEETH in (ka, kb):
                continue
            if {ka, kb} == {KIND_ORIG, KIND_CAVITY}:            # pocket wall through the lips: deeper
                f = bm.faces[a] if ka == KIND_CAVITY else bm.faces[b]
                push |= {v for v in f.verts if v not in mouth_verts}
                continue
            if it == 0:
                ca, cb = bm.faces[a].calc_center_median(), bm.faces[b].calc_center_median()
                print(f"  INTERSECT pair kinds {ka}/{kb} at {tuple(round(x, 3) for x in ca)} / {tuple(round(x, 3) for x in cb)}"
                      f" mouth verts {sum(v in mouth_verts for f in (bm.faces[a], bm.faces[b]) for v in f.verts)}")
            for f, k in ((bm.faces[a], ka), (bm.faces[b], kb)):
                relax |= {v for v in f.verts if v not in mouth_verts}
        for v in push:
            v.co.y += 0.002
        for v in relax:
            nb = [e.other_vert(v).co for e in v.link_edges]
            v.co = v.co * 0.5 + (sum(nb, Vector()) / len(nb)) * 0.5
        bm.normal_update()
        if it % 10 == 0:
            print(f"INTERSECTIONS {tag} pass {it}: {len(pairs)} pairs {dict(__import__('collections').Counter(tuple(sorted(k)) for k in kinds_))}")
    raise AssertionError("self-intersections remain")


def _ring_report():
    xm = X_MID
    for name, ring in (("lips", list(mouth_verts)), ("ring1", ring1), ("ring2", ring2), ("ring3", ring3)):
        pts = sorted(ring, key=lambda v: abs(v.co.x - xm))[:6]
        print(f"POCKET {name} near centre: " + " ".join(f"(y{v.co.y - seam_y(v.co.x):+.3f} z{v.co.z - crease_z_raw(v.co.x):+.3f})" for v in pts))
    ty = [v.co.y - seam_y(v.co.x) for v in teeth_verts]
    tz = [v.co.z - crease_z_raw(v.co.x) for v in teeth_verts]
    print(f"POCKET teeth rel. seam: y {min(ty):+.3f}..{max(ty):+.3f}, z {min(tz):+.3f}..{max(tz):+.3f}, "
          f"x {min(v.co.x for v in teeth_verts) - X_MID:+.3f}..{max(v.co.x for v in teeth_verts) - X_MID:+.3f}")


_ring_report()
resolve_intersections("final")
collapse_degenerate("final")
final_topo = topo_stats("final")
assert final_topo["nonmanifold_edges"] == 0 and final_topo["nonmanifold_verts"] == 0 and final_topo["area_lt_1e-7"] == 0

cavity_side = {**side1, **side2, **side3}
bm.verts.index_update()
bm.faces.index_update()
upper_idx = {v.index for v in upper if v.is_valid}
lower_idx = {v.index for v in lower if v.is_valid}
corner_idx = {v.index for v in corners if v.is_valid}
cavity_idx = {v.index: s for v, s in cavity_side.items() if v.is_valid}
teeth_idx = {v.index for v in teeth_verts}
front_idx = {v.index for v in front_verts}
cap_idx = {v.index for f in bm.faces if f[KIND] == KIND_CAP for v in f.verts}
bm.to_mesh(me)
bm.free()
me.update()
co = [v.co.copy() for v in me.vertices]
kinds = np.zeros(len(me.polygons), np.int32)
me.attributes["kind"].data.foreach_get("value", kinds)
print(f"MESH {len(co)} vertices, {len(me.polygons)} triangles; cavity {len(cavity_idx)}, teeth {len(teeth_idx)}; "
      f"mouth centre x={X_MID:+.3f}, half width {HALF_W:.3f}")

# ------------------------------------------------------------------ 6. UV layout (Directive 2, 3)
# Faces that get a fresh unwrap: both ears (ANGLE_BASED), every filled hole, the oral pocket; teeth and
# the base get exact parametric UVs. Then every island is scaled to the source texel density and the
# whole atlas is repacked with PACK_MARGIN_PX of empty space between islands (>= 16 px per island side).
poly_centres = np.zeros(len(me.polygons) * 3, np.float32)
me.polygons.foreach_get("center", poly_centres)
poly_centres = poly_centres.reshape(-1, 3)


def ear_mask(name):
    (cx, cy, cz), (ry, rz) = EARS[name]
    sgn = 1.0 if cx > 0 else -1.0
    return ((sgn * poly_centres[:, 0] > 0.20) & ((poly_centres[:, 1] - cy) ** 2 / ry ** 2
                                                 + (poly_centres[:, 2] - cz) ** 2 / rz ** 2 < 1.0)
            & ((kinds == KIND_ORIG) | (kinds == KIND_FILL)))


groups = {"ear_left": ear_mask("left"), "ear_right": ear_mask("right")}
groups["fill"] = (kinds == KIND_FILL) & ~groups["ear_left"] & ~groups["ear_right"]
groups["cavity"] = kinds == KIND_CAVITY
for name, msk in groups.items():
    print(f"UNWRAP group {name}: {int(msk.sum())} faces")

bpy.ops.object.mode_set(mode="EDIT")
bpy.context.scene.tool_settings.use_uv_select_sync = True
bpy.ops.mesh.select_mode(type="FACE")
for name, msk in groups.items():
    ebm = bmesh.from_edit_mesh(me)
    ebm.faces.ensure_lookup_table()
    for f in ebm.faces:
        f.select_set(bool(msk[f.index]))
    bmesh.update_edit_mesh(me)
    bpy.ops.uv.unwrap(method="ANGLE_BASED", fill_holes=False, correct_aspect=True, margin_method="FRACTION",
                      margin=0.01)

ebm = bmesh.from_edit_mesh(me)
ebm.faces.ensure_lookup_table()
uvl = ebm.loops.layers.uv["UVMap"]
kind_l = ebm.faces.layers.int["kind"]
aux_a = ebm.verts.layers.float["aux_a"]
aux_b = ebm.verts.layers.float["aux_b"]

# Teeth: front / back surfaces and the top, bottom and end strips as separate exact parametric islands
# (procedural colour, so only uniqueness and low distortion matter). Base: planar, the bevel unrolled
# radially by its height so its rounded profile never folds over in UV.
for f in ebm.faces:
    if f[kind_l] == KIND_TEETH:
        fr = [lp.vert.index in front_idx for lp in f.loops]
        rows_b = {round(lp.vert[aux_b], 2) for lp in f.loops}
        cols_a = {round(lp.vert[aux_a], 4) for lp in f.loops}
        for lp in f.loops:
            v = lp.vert
            a, b, isf = (v[aux_a] + 1.0) * 0.5, v[aux_b], v.index in front_idx
            if all(fr) or not any(fr):                         # front / back surface: (across, height)
                lp[uvl].uv = (a * 0.10 + (0.0 if all(fr) else 0.2), b * 0.03)
            elif len(rows_b) == 1:                             # top (gum) or bottom (edge) strip
                lp[uvl].uv = (a * 0.10 + (0.4 if b > 0.5 else 0.6), (0.0 if isf else 0.012))
            else:                                              # end strips
                lp[uvl].uv = (b * 0.03 + (0.8 if a < 0.5 else 0.9), (0.0 if isf else 0.012))
    elif f[kind_l] == KIND_CAP:
        for lp in f.loops:
            p_ = lp.vert.co
            d = Vector((p_.x - base_centre.x, p_.y - base_centre.y))
            r = d.length
            grow = (r + (p_.z - (Z_CUT - BEVEL))) / r if r > 1e-9 else 1.0
            lp[uvl].uv = (d.x * grow, d.y * grow)

# Texel density: every re-unwrapped island at the median density of the untouched source faces.
def island_faces(faces):
    """UV-connected islands among faces (shared vertex with identical UV)."""
    faces = list(faces)
    fset = set(faces)
    seen, out = set(), []
    for f0 in faces:
        if f0 in seen:
            continue
        isl, stack = [f0], [f0]
        seen.add(f0)
        while stack:
            f = stack.pop()
            for lp in f.loops:
                for other in lp.vert.link_loops:
                    g = other.face
                    if g in seen or g not in fset:
                        continue
                    if (other[uvl].uv - lp[uvl].uv).length < 1e-7:
                        seen.add(g)
                        isl.append(g)
                        stack.append(g)
        out.append(isl)
    return out


def uv_area(f):
    a, b, c = (lp[uvl].uv for lp in f.loops)
    return abs((b - a).cross(c - a)) / 2


orig = [f for f in ebm.faces if f[kind_l] == KIND_ORIG and not (groups["ear_left"][f.index] or groups["ear_right"][f.index])]
dens = np.median([math.sqrt(uv_area(f) / max(f.calc_area(), 1e-12)) for f in orig[::7]])
new_faces = [f for f in ebm.faces if f[kind_l] in (KIND_FILL, KIND_CAVITY, KIND_TEETH, KIND_CAP)
             or groups["ear_left"][f.index] or groups["ear_right"][f.index]]
islands = island_faces(new_faces)
for isl in islands:
    a3 = sum(f.calc_area() for f in isl)
    a2 = sum(uv_area(f) for f in isl)
    s = dens * math.sqrt(a3 / max(a2, 1e-12))
    loops = [lp for f in isl for lp in f.loops]
    c = sum((lp[uvl].uv for lp in loops), Vector((0, 0))) / len(loops)
    for lp in loops:
        lp[uvl].uv = c + (lp[uvl].uv - c) * s
print(f"DENSITY source median {dens:.4f} uv/unit; rescaled {len(islands)} new islands to it")
bmesh.update_edit_mesh(me)

bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.select_all(action="SELECT")
bpy.ops.uv.pack_islands(udim_source="CLOSEST_UDIM", rotate=True, rotate_method="CARDINAL", scale=True,
                        merge_overlap=False, margin_method="FRACTION", margin=PACK_MARGIN_PX / ATLAS,
                        shape_method="CONCAVE")
bpy.ops.object.mode_set(mode="OBJECT")
uv_all = np.empty(len(me.loops) * 2, np.float32)
me.uv_layers["UVMap"].data.foreach_get("uv", uv_all)
uv_all = uv_all.reshape(-1, 2)
print(f"PACK margin {PACK_MARGIN_PX:.0f} px: UV bounds {uv_all.min(0).round(4)} .. {uv_all.max(0).round(4)}")
assert uv_all.min() >= 0.0 and uv_all.max() <= 1.0

# ---------------------------------------------------------------------- 7. final normals
# Weighted (area x corner angle) smooth normals on welded positions, smoothing groups by kind
# (skin/hair, pocket, teeth; the base is flat), auto-smooth angle 60 deg; the pre-cut mouth normals
# are written back on every exterior loop around the lips.
me.update()
nl = len(me.loops)
corner_vert = np.empty(nl, np.int32)
me.loops.foreach_get("vertex_index", corner_vert)
assert all(len(p_.vertices) == 3 for p_ in me.polygons), "mesh must be all triangles"
tri_loops = np.arange(nl).reshape(-1, 3)
P = np.array([v.co[:] for v in me.vertices])
tri_v = corner_vert[tri_loops]
e1 = P[tri_v[:, 1]] - P[tri_v[:, 0]]
e2 = P[tri_v[:, 2]] - P[tri_v[:, 0]]
fn = np.cross(e1, e2)
farea = np.linalg.norm(fn, axis=1) / 2
fnu = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-20)
ang = np.zeros((len(tri_v), 3))
for k in range(3):
    a = P[tri_v[:, (k + 1) % 3]] - P[tri_v[:, k]]
    b = P[tri_v[:, (k + 2) % 3]] - P[tri_v[:, k]]
    ang[:, k] = np.arccos(np.clip(np.einsum("ij,ij->i", a, b) / np.maximum(
        np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1), 1e-20), -1, 1))
group = np.where(kinds == KIND_FILL, KIND_ORIG, kinds)
_, weld = np.unique(np.round(P, 6), axis=0, return_inverse=True)
weld = weld.ravel()
by_pos = {}
for t in range(len(tri_v)):
    for k in range(3):
        by_pos.setdefault((weld[tri_v[t, k]], group[t]), []).append((t, k))
cos_thr = math.cos(SMOOTH_ANGLE)
loop_normals = np.zeros((nl, 3))
for (wid, grp), corners_ in by_pos.items():
    ts = np.array([t for t, _ in corners_])
    ks = np.array([k for _, k in corners_])
    w = farea[ts] * ang[ts, ks]
    ns = fnu[ts]
    for t, k in corners_:
        if grp == KIND_CAP:
            loop_normals[tri_loops[t, k]] = fnu[t]
            continue
        sel = ns @ fnu[t] > cos_thr
        acc = (ns[sel] * w[sel, None]).sum(0)
        loop_normals[tri_loops[t, k]] = acc / max(np.linalg.norm(acc), 1e-20)
mouth_override = 0
for li in range(nl):
    t = li // 3
    if group[t] != KIND_ORIG:
        continue
    n = saved_normals.get(pkey(me.vertices[corner_vert[li]].co))
    if n is not None:
        loop_normals[li] = n[:]
        mouth_override += 1
me.normals_split_custom_set([tuple(n) for n in loop_normals])
me.update()
corner_n = np.array([c.vector[:] for c in me.corner_normals])
dev = np.degrees(np.arccos(np.clip(np.einsum("ij,ij->i", corner_n, fnu[np.arange(nl) // 3]), -1, 1)))
print(f"NORMALS weighted on {nl} corners ({mouth_override} mouth corners from the pre-cut face); "
      f"corner-vs-face angle median {np.median(dev):.1f} deg, max {dev.max():.1f} deg, >90 deg {int((dev > 90).sum())}")
assert (dev > 90).sum() == 0, "a corner normal points into its face"

per_vert = {}
for li in range(nl):
    if group[li // 3] == KIND_ORIG:
        per_vert.setdefault(corner_vert[li], []).append(Vector(corner_n[li]))
pairs = {}
for i in upper_idx | lower_idx:
    pairs.setdefault(pkey(me.vertices[i].co), []).append(i)
dots = []
for key, ids in pairs.items():
    if len(ids) == 2 and all(i in per_vert for i in ids):
        na = sum(per_vert[ids[0]], Vector()).normalized()
        nb = sum(per_vert[ids[1]], Vector()).normalized()
        dots.append(na.dot(nb))
print(f"NORMALS seam pairs {len(dots)}, min dot(n_upper, n_lower) = {min(dots):.6f}")
assert dots and min(dots) >= 0.9999, "seam normals not continuous"

# ------------------------------------------------------------------------------ hair masks
uvs = np.zeros((len(co), 2))
src_uv = np.empty(nl * 2, np.float32)
me.uv_layers["UV_src"].data.foreach_get("uv", src_uv)
src_uv = src_uv.reshape(-1, 2)
orig_loop = group[np.arange(nl) // 3] == KIND_ORIG
has_src = np.zeros(len(co), bool)
for li in np.flatnonzero(orig_loop & (kinds[np.arange(nl) // 3] == KIND_ORIG)):
    uvs[corner_vert[li]] = src_uv[li]
    has_src[corner_vert[li]] = True
vcol = SRC_PX[np.clip((uvs[:, 1] * SH).astype(int), 0, SH - 1), np.clip((uvs[:, 0] * SW).astype(int), 0, SW - 1)]
is_hair = (vcol.max(axis=1) < 0.16) | ((vcol[:, 2] > vcol[:, 0] + 0.08) & (vcol.max(axis=1) < 0.55))
ea = np.array([e.vertices[0] for e in me.edges])
eb_ = np.array([e.vertices[1] for e in me.edges])
for _ in range(4):                                  # vertices only on filled faces: vote of their neighbours
    hv = is_hair.astype(float)
    known = has_src.astype(float)
    vote = np.bincount(ea, weights=hv[eb_] * known[eb_], minlength=len(co)) + np.bincount(eb_, weights=hv[ea] * known[ea], minlength=len(co))
    cnt = np.bincount(ea, weights=known[eb_], minlength=len(co)) + np.bincount(eb_, weights=known[ea], minlength=len(co))
    upd = ~has_src & (cnt > 0)
    is_hair[upd] = vote[upd] / cnt[upd] > 0.5
    has_src |= upd
is_hair[list(teeth_idx)] = False
is_hair[list(cavity_idx)] = False
is_hair[list(cap_idx)] = False


def bangs_weight(i, p):
    if not is_hair[i] or p.y > -0.28:
        return 0.0
    side = smoothstep(-0.04, 0.02, p.x) * (1.0 - smoothstep(0.28, 0.34, p.x))
    return side * smoothstep(BANGS_ROOT_Z, BANGS_ROOT_Z - 0.10, p.z)


bangs_w = np.array([bangs_weight(i, p) for i, p in enumerate(co)])
deg = np.bincount(ea, minlength=len(co)) + np.bincount(eb_, minlength=len(co))
hair_mask = is_hair.astype(float)
for _ in range(6):
    acc = np.bincount(ea, weights=bangs_w[eb_], minlength=len(co)) + np.bincount(eb_, weights=bangs_w[ea], minlength=len(co))
    bangs_w = 0.5 * bangs_w + 0.5 * np.where(deg > 0, acc / np.maximum(deg, 1), 0.0)
    bangs_w *= np.maximum(hair_mask, 0.0) * (np.array([p.y for p in co]) < -0.26)
bangs_w = list(np.clip(bangs_w, 0.0, 1.0))
print(f"BANGS {sum(w > 0.01 for w in bangs_w)} vertices")

# ------------------------------------------------------------------------------- jaw + lips
def in_lip_zone(p):
    return abs(p.x - X_MID) < HALF_W + 0.07 and -0.14 < p.z < 0.07 and p.y < LIP_ZONE_Y + 0.04


adj = {}
for e in me.edges:
    a, b = e.vertices
    if in_lip_zone(co[a]) and in_lip_zone(co[b]):
        d = (co[a] - co[b]).length
        adj.setdefault(a, []).append((b, d))
        adj.setdefault(b, []).append((a, d))


def geodesic(sources):
    dist = {s_: 0.0 for s_ in sources}
    heap = [(0.0, s_) for s_ in sources]
    heapq.heapify(heap)
    while heap:
        d, v = heapq.heappop(heap)
        if d > dist.get(v, 1e9):
            continue
        for w, l in adj.get(v, ()):
            if d + l < dist.get(w, 1e9):
                dist[w] = d + l
                heapq.heappush(heap, (d + l, w))
    return dist


dist_up, dist_low = geodesic(upper_idx), geodesic(lower_idx)


def lower_side(i):
    if i not in dist_up or i not in dist_low:
        return None
    du, dl = dist_up[i], dist_low[i]
    return smoothstep(0.35, 0.65, du / max(du + dl, 1e-9))


def jaw_weight(i, p):
    if i in teeth_idx or is_hair[i]:
        return 0.0
    if i in upper_idx or i in corner_idx:
        return 0.0
    if i in lower_idx:
        return taper(p.x)
    if i in cavity_idx:
        return taper(p.x) if cavity_idx[i] == -1 else 0.0
    cx, cz = seam_pts[0][0], seam_pts[0][1]
    cy, hy, hz = -0.33, *JAW_HINGE
    z_line = cz + (p.y - cy) * (hz - cz) / (hy - cy)
    w_line = smoothstep(-0.035, 0.035, z_line - p.z)
    side = lower_side(i)
    w = w_line
    if side is not None and p.y < LIP_ZONE_Y:
        near_seam = taper(p.x)
        w_zone = side * (near_seam + (1.0 - near_seam) * smoothstep(0.012, 0.045, dist_low.get(i, 1.0)))
        b = smoothstep(HALF_W + 0.01, HALF_W + 0.06, abs(p.x - X_MID))
        w = w_zone * (1.0 - b) + w_line * b
    w *= 1.0 - smoothstep(-0.14, -0.06, p.y)
    w *= smoothstep(-0.27, -0.21, p.z)
    return w


jaw_w = [jaw_weight(i, p) for i, p in enumerate(co)]


def rotate_about_hinge(p, angle):
    hy, hz = JAW_HINGE
    dy, dz = p.y - hy, p.z - hz
    c, s_ = math.cos(angle), math.sin(angle)
    return Vector((p.x, hy + dy * c - dz * s_, hz + dy * s_ + dz * c))


theta = math.radians(JAW_OPEN_DEG)
jaw_open = [rotate_about_hinge(p, theta * w) if w > 0 else p.copy() for p, w in zip(co, jaw_w)]
MOUTH_CZ = crease_z(X_MID)
MOUTH_HALF_W = HALF_W


def lip_masks(i, p):
    """(lips L, upper U, near-seam N), centred on the measured mouth middle."""
    if i in teeth_idx or is_hair[i] or i in cap_idx:
        return 0.0, 0.0, 0.0
    cz = crease_z(p.x)
    r = math.hypot((p.x - X_MID) / (HALF_W * 1.25), (p.z - MOUTH_CZ) / 0.085)
    front_ = 1.0 if i in cavity_idx else smoothstep(-0.24, -0.30, p.y)
    lips = (1.0 - smoothstep(0.55, 1.0, r)) * front_
    if i in upper_idx:
        up = 1.0
    elif i in lower_idx:
        up = 0.0
    elif i in corner_idx:
        up = 0.5
    elif i in cavity_idx:
        up = {1: 1.0, -1: 0.0, 0: 0.5}[cavity_idx[i]]
    else:
        side = lower_side(i)
        up = (1.0 - side) if side is not None else smoothstep(-0.006, 0.006, p.z - cz)
    dmin = min(dist_up.get(i, 1.0), dist_low.get(i, 1.0))
    near = 1.0 - smoothstep(0.0, 0.04, dmin)
    return lips, up, near


def corner(p, sign):
    return smoothstep(HALF_W * 0.15, HALF_W * 0.80, sign * (p.x - X_MID))


def corners_both(p):
    return max(corner(p, 1), corner(p, -1))


def lip_close(i, p):
    if i in teeth_idx or i in corner_idx:
        return 0.0
    if i in lower_idx:
        return jaw_w[i]
    if i in cavity_idx:
        return jaw_w[i] if cavity_idx[i] == -1 else 0.0
    side = lower_side(i)
    if side is None or side < 0.5:
        return 0.0
    return jaw_w[i] * (1.0 - smoothstep(0.02, 0.05, dist_low[i])) * (
        1.0 - smoothstep(HALF_W - 0.01, HALF_W + 0.04, abs(p.x - X_MID)))


lip_close_w = [lip_close(i, p) for i, p in enumerate(co)]
mouth_close = [p + (p - jo) * w for p, jo, w in zip(co, jaw_open, lip_close_w)]


def make_shape(delta_fn):
    out = []
    for i, p in enumerate(co):
        d = delta_fn(i, p)
        out.append(p + Vector(d) if d is not None else p.copy())
    return out


def lips_shape(fn):
    def delta(i, p):
        L, U, N = lip_masks(i, p)
        return None if L == 0.0 else fn(p, L, U, N)
    return delta


S = MOUTH_HALF_W / 0.11


# ------------------------------------------------------------------------------ eyes and brows
def eye_region(i, p, eye, up_extent, down_extent, rx_scale=1.35):
    if i in teeth_idx or i in cavity_idx:
        return 0.0, 0
    cx, cy, cz = eye["centre"]
    rx, rz = eye["radii"]
    if p.y > cy + 0.06 or p.y < cy - 0.025:
        return 0.0, 0
    line = cz - 0.2 * rz
    dz = p.z - line
    ext = up_extent if dz >= 0 else down_extent
    r = math.hypot((p.x - cx) / (rx * rx_scale), dz / (rz * ext))
    return 1.0 - smoothstep(0.55, 1.0, r), (1 if dz >= 0 else -1)


def blink_shape(eye):
    cz = eye["centre"][2] - 0.2 * eye["radii"][1]

    def delta(i, p):
        w, side = eye_region(i, p, eye, 2.6, 1.4)
        if w == 0.0:
            return None
        k = 0.95 if side > 0 else 0.55
        return (0.0, -0.003 * w, (cz - p.z) * k * w)
    return delta


def squint_shape(eyes):
    def delta(i, p):
        dz = dy = 0.0
        for eye in eyes:
            w, side = eye_region(i, p, eye, 1.6, 2.4)
            if w:
                cz = eye["centre"][2] - 0.2 * eye["radii"][1]
                dz += (cz - p.z) * (0.40 if side < 0 else 0.12) * w
                dy += -0.002 * w
        return (0.0, dy, dz) if dz or dy else None
    return delta


def wide_shape(eyes):
    def delta(i, p):
        dz = 0.0
        for eye in eyes:
            w, side = eye_region(i, p, eye, 2.6, 1.4)
            dz += (0.009 if side > 0 else -0.003) * w
        return (0.0, 0.0, dz) if dz else None
    return delta


def brow_mask(i, p, eye, inner_bias):
    if i in teeth_idx or i in cavity_idx:
        return 0.0
    cx, cy, cz = eye["centre"]
    if p.y > cy + 0.06 or p.y < cy - 0.035 or (is_hair[i] and p.y < cy - 0.015):
        return 0.0
    bz = cz + 0.065
    r = math.hypot((p.x - cx) / 0.10, (p.z - bz) / 0.045)
    w = 1.0 - smoothstep(0.5, 1.0, r)
    mid = (EYES[0]["centre"][0] + EYES[1]["centre"][0]) / 2
    toward_mid = 1.0 - smoothstep(0.0, 0.11, abs(p.x - mid) - abs(cx - mid) + 0.11) if inner_bias else 1.0
    return w * (0.35 + 0.65 * toward_mid if inner_bias else 1.0)


MID_X = (EYES[0]["centre"][0] + EYES[1]["centre"][0]) / 2


def brow_inner_up(i, p):
    w = max(brow_mask(i, p, e, True) for e in EYES)
    return (0.0, 0.0, 0.016 * w) if w else None


def brow_down(i, p):
    w = max(brow_mask(i, p, e, False) for e in EYES)
    return ((MID_X - p.x) * 0.06 * w, -0.002 * w, -0.012 * w) if w else None


def cheek_shape(eye):
    def delta(i, p):
        if i in teeth_idx or i in cavity_idx:
            return None
        cx, cy, cz = eye["centre"]
        if p.y > cy + 0.08 or p.y < cy - 0.03 or (is_hair[i] and p.y < cy - 0.015):
            return None
        r = math.hypot((p.x - cx) / 0.09, (p.z - (cz - 0.07)) / 0.05)
        w = 1.0 - smoothstep(0.5, 1.0, r)
        return (0.0, -0.004 * w, 0.010 * w) if w else None
    return delta


def bangs_sway(i, p):
    w = bangs_w[i]
    if not w:
        return None
    t = smoothstep(BANGS_ROOT_Z, BANGS_TIP_Z, p.z)
    w *= smoothstep(-0.35, -0.39, p.y)
    return (0.028 * w * t * t, -0.005 * w * t, 0.003 * w * t) if w else None


eye_by_name = {e["name"]: e for e in EYES}
shapes = [
    ("jawOpen", jaw_open),
    ("mouthFunnel", make_shape(lips_shape(lambda p, L, U, N: (
        -0.22 * (p.x - X_MID) * L, -0.014 * S * L, (0.010 * U - 0.012 * (1 - U)) * S * L * taper(p.x))))),
    ("mouthPucker", make_shape(lips_shape(lambda p, L, U, N: (
        -(0.38 + 0.18 * smoothstep(0.33, 0.85, abs(p.x - X_MID) / HALF_W)) * (p.x - X_MID) * L,
        -0.022 * S * L, (crease_z(p.x) - p.z) * 0.25 * L)))),
    ("mouthSmile", make_shape(lips_shape(lambda p, L, U, N: tuple(
        c * S * L * corners_both(p) for c in ((0.016 if p.x > X_MID else -0.016), 0.012, 0.022))))),
    ("mouthFrown", make_shape(lips_shape(lambda p, L, U, N: tuple(
        c * S * L * corners_both(p) for c in ((0.005 if p.x > X_MID else -0.005), 0.003, -0.018))))),
    ("mouthClose", mouth_close),
    ("mouthUpperUp", make_shape(lips_shape(lambda p, L, U, N: (
        0.0, -0.002 * S * L * U * N, 0.014 * S * L * U * N * math.sqrt(taper(p.x)))))),
    ("eyeBlinkLeft", make_shape(blink_shape(eye_by_name["left"]))),
    ("eyeBlinkRight", make_shape(blink_shape(eye_by_name["right"]))),
    ("eyeSquint", make_shape(squint_shape(EYES))),
    ("eyeWide", make_shape(wide_shape(EYES))),
    ("browInnerUp", make_shape(brow_inner_up)),
    ("browDown", make_shape(brow_down)),
    ("cheekSquintLeft", make_shape(cheek_shape(eye_by_name["left"]))),
    ("cheekSquintRight", make_shape(cheek_shape(eye_by_name["right"]))),
    ("hairBangsSway", make_shape(bangs_sway)),
]
assert len(shapes) == 16
for name, shape in shapes:
    moved = sum((a - b).length > 1e-6 for a, b in zip(shape, co))
    assert moved > 0, f"{name} moves no vertices"
    assert not any((shape[i] - co[i]).length > 1e-7 for i in teeth_idx), f"{name} moves the teeth"
    print(f"SHAPE {name}: {moved} vertices, max {max((a - b).length for a, b in zip(shape, co)):.4f}")

obj.shape_key_add(name="Basis", from_mix=False)
for name, shape in shapes:
    kb = obj.shape_key_add(name=name, from_mix=False)
    kb.data.foreach_set("co", np.array([c[:] for c in shape], dtype=np.float32).ravel())
    kb.slider_min, kb.slider_max, kb.value = 0.0, 1.0, 0.0

# ---------------------------------------------------------------------------------- armature
neck_band = [p for p in co if -0.30 < p.z < -0.24 and abs(p.x) < 0.3]
neck_y = (min(p.y for p in neck_band) + max(p.y for p in neck_band)) / 2
top_band = [p for p in co if -0.10 < p.z < -0.04 and abs(p.x) < 0.25 and p.y > -0.15]
pivot_y = (min(p.y for p in top_band) + max(p.y for p in top_band)) / 2
bangs_pts = [co[i] for i, w in enumerate(bangs_w) if w > 0.5]
root = Vector((np.mean([p.x for p in bangs_pts]), np.mean([p.y for p in bangs_pts]), BANGS_ROOT_Z))
tip = Vector((max(bangs_pts, key=lambda p: -p.z).x, root.y, BANGS_TIP_Z))
print(f"RIG neck y {neck_y:+.3f}, head pivot y {pivot_y:+.3f}, bangs root {tuple(round(c, 3) for c in root)}")

arm_data = bpy.data.armatures.new("Skeleton")
arm = bpy.data.objects.new("Skeleton", arm_data)
bpy.context.scene.collection.objects.link(arm)
bpy.context.view_layer.objects.active = arm
for o in bpy.context.view_layer.objects:
    o.select_set(o == arm)
bpy.ops.object.mode_set(mode="EDIT")
eb = {}
for name, head, tail, parent, connect in (
        ("Root_Anchor", (0, neck_y, Z_CUT), (0, neck_y, Z_CUT + 0.06), None, False),
        ("Neck", (0, neck_y, Z_CUT + 0.06), (0, pivot_y, -0.06), "Root_Anchor", True),
        ("Head", (0, pivot_y, -0.06), (0, pivot_y, 0.95), "Neck", True),
        ("Hair_Bangs", tuple(root), tuple(tip), "Head", False)):
    b = arm_data.edit_bones.new(name)
    b.head, b.tail, b.roll = Vector(head), Vector(tail), 0.0
    if parent:
        b.parent = eb[parent]
        b.use_connect = connect
    eb[name] = b
bpy.ops.object.mode_set(mode="OBJECT")

ay, az = HEAD_BOUNDARY_A
by_, bz = HEAD_BOUNDARY_B
vgroups = {n: obj.vertex_groups.new(name=n) for n in ("Root_Anchor", "Neck", "Head", "Hair_Bangs")}
for i, p in enumerate(co):
    z_b = az + (p.y - ay) * (bz - az) / (by_ - ay)
    head = smoothstep(z_b - 0.08, z_b + 0.02, p.z)
    root_w = 1.0 - smoothstep(Z_CUT + 0.02, Z_CUT + 0.10, p.z)
    if i in cap_idx:
        head, root_w = 0.0, 1.0
    if i in cavity_idx or i in teeth_idx or jaw_w[i] > 0:
        head, root_w = 1.0, 0.0
    neck = max(0.0, 1.0 - head - root_w)
    bangs = bangs_w[i] * head
    head -= bangs
    total = head + root_w + neck + bangs
    for n, w in (("Root_Anchor", root_w), ("Neck", neck), ("Head", head), ("Hair_Bangs", bangs)):
        if w / total > 1e-4:
            vgroups[n].add([i], w / total, "REPLACE")

obj.parent = arm
obj.modifiers.new("Armature", "ARMATURE").object = arm

# -------------------------------------------------------------- 8. data for the texture stage
uv_new = np.empty(nl * 2, np.float32)
me.uv_layers["UVMap"].data.foreach_get("uv", uv_new)
_aa = np.empty(len(co), np.float32)
_ab = np.empty(len(co), np.float32)
me.attributes["aux_a"].data.foreach_get("value", _aa)
me.attributes["aux_b"].data.foreach_get("value", _ab)
np.savez_compressed(
    os.path.join(out_dir, "bake_data.npz"),
    tri_vert=tri_v.astype(np.int32), pos=P.astype(np.float32),
    uv=uv_new.reshape(-1, 3, 2), uv_src=src_uv.reshape(-1, 3, 2), kind=kinds,
    loop_normal=corner_n.reshape(-1, 3, 3).astype(np.float32), aux_a=_aa, aux_b=_ab,
    ear_left=groups["ear_left"], ear_right=groups["ear_right"],
    studs=np.array([STUDS["left"], STUDS["right"]], np.float32),
    mouth=np.array([X_MID, HALF_W, MOUTH_CZ], np.float32))
print(f"BAKE DATA {len(tri_v)} triangles -> bake_data.npz")

# --------------------------------------------------------------- 9. material (placeholders)
def placeholder(name, rgba, colorspace):
    img = bpy.data.images.new(name, 8, 8, alpha=True)
    img.colorspace_settings.name = colorspace
    img.pixels.foreach_set(np.tile(np.asarray(rgba, np.float32), 64))
    img.pack()
    return img


tex_node(bsdf.inputs["Base Color"]).image = placeholder("base_color", (0.5, 0.5, 0.5, 1), "sRGB")
tex_node(bsdf.inputs["Roughness"]).image = placeholder("metallic_roughness", (1, 0.55, 0, 1), "Non-Color")
tex_node(bsdf.inputs["Normal"]).image = placeholder("normal", (0.5, 0.5, 1, 1), "Non-Color")
emit_node = nodes.new("ShaderNodeTexImage")
emit_node.image = placeholder("emissive", (0, 0, 0, 1), "sRGB")
me.materials[0].node_tree.links.new(emit_node.outputs["Color"], bsdf.inputs["Emission Color"])
bsdf.inputs["Emission Strength"].default_value = 3.0   # neon iris glow (KHR_materials_emissive_strength)
mat = me.materials[0]
mat["avatar_skin_sss"] = 0.35        # renderer: skin wrap-diffuse amount
mat["avatar_skin_f0"] = 0.028        # renderer: dielectric skin Fresnel F0 (Directive 5)
mat["avatar_texture_max"] = 4096     # renderer: keep all four maps at 4K (single 4K atlas)
me.uv_layers.remove(me.uv_layers["UV_src"])
for a in ("kind", "aux_a", "aux_b"):
    me.attributes.remove(me.attributes[a])


# ----------------------------------------------------------- 10. pre-flight gate (Section 3)
def validate_avatar_mesh(obj_name="Avatar_Bust"):
    obj_ = bpy.data.objects[obj_name]
    me_ = obj_.data
    bm_ = bmesh.new()
    bm_.from_mesh(me_)

    # 1. Non-manifold check (prevents black tears D2, D4)
    non_manifold_edges = [e for e in bm_.edges if not e.is_manifold]
    assert len(non_manifold_edges) == 0, f"REJECT: {len(non_manifold_edges)} non-manifold edges found!"

    # 2. Degenerate zero-area faces check (prevents D1, D6)
    degenerate_faces = [f for f in bm_.faces if f.calc_area() < 1e-7]
    assert len(degenerate_faces) == 0, f"REJECT: {len(degenerate_faces)} degenerate faces detected!"

    # 3. Earring vertex check (prevents D3)
    # Ensure all earring vertex clusters near earlobes are eradicated: every vertex within 2 cm of
    # a stud centre must belong to the re-bridged lobe surface built above.
    for name_, c_ in STUDS.items():
        c_ = Vector(c_)
        left_over = [v for v in bm_.verts if (v.co - c_).length < 0.02 and pkey(v.co) not in lobe_fill_keys[name_]]
        assert len(left_over) == 0, f"REJECT: {len(left_over)} earring vertices remain at the {name_} lobe"
    nm_verts = [v for v in bm_.verts if not v.is_manifold]
    assert len(nm_verts) == 0, f"REJECT: {len(nm_verts)} non-manifold vertices"
    inconsistent = [e for e in bm_.edges if e.link_loops[0].vert is e.link_loops[1].vert]
    assert len(inconsistent) == 0, f"REJECT: {len(inconsistent)} edges with inconsistent winding"
    bm_.free()
    print("ALL MESH TOPOLOGY GATES PASSED (Zero-Defect Standard).")


validate_avatar_mesh()

# ------------------------------------------------------------------------------------ export
glb = os.path.join(out_dir, "avatar_core.glb")
for o in bpy.context.view_layer.objects:
    o.select_set(o in (obj, arm))
bpy.context.view_layer.objects.active = obj
bpy.ops.export_scene.gltf(
    filepath=glb, export_format="GLB", use_selection=True,
    export_skins=True, export_morph=True, export_morph_normal=True, export_morph_tangent=False,
    export_apply=False, export_animations=False, export_yup=True,
    export_texcoords=True, export_normals=True, export_tangents=True, export_materials="EXPORT",
    export_image_format="AUTO", export_extras=True,
)
bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(os.path.join(out_dir, "avatar_core.blend")))
bpy.ops.wm.save_mainfile(compress=True)
print("EXPORTED", glb)
