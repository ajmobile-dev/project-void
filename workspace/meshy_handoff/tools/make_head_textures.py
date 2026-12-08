"""Texture stage of the human head build (fix-immediately.md Directives 2-5): builds the single 4K PBR
atlas for the repacked mesh from build_head_avatar.py and writes it into the GLB.

    python make_head_textures.py <source.glb> <rigged_dir>

Reads <rigged_dir>/bake_data.npz and avatar_core.glb (placeholder maps), writes <rigged_dir>/textures/
{base_color, metallic_roughness, normal, emissive}.png (4096 x 4096; normal map 16-bit) and replaces the
four images inside avatar_core.glb.

Per texel of the new atlas (triangle + barycentrics from a conservative rasteriser):
  * source faces: colour / roughness resampled (bicubic) from the source maps at the source UV, after
    the source maps were gutter-filled so no unmapped black is ever sampled; tangent-space normals are
    converted from the source UV frame to the new UV frame per triangle (exact for moved islands)
  * filled holes / the re-bridged earlobes: inpainted from the nearest source surface in 3D
  * mismatched texture patches (hair-coloured texels on the ears, skin-coloured texels on the hair,
    grey earring crust on the lobes) repainted from the correct surface nearby in 3D
  * oral pocket, teeth, collar base: procedural (AO in the red channel)
  * roughness: skin 0.56 (neck, cheeks), 0.30 at the nose bridge, lip wetline and forehead centre,
    lower-lid wetline 0.10, hair 0.60; metallic 0
  * eyes: iris glow with a soft limbal falloff, dark limbal ring, mucosal lower-lid wetline
  * nostrils: inner nostril cavity #1A0E0B
  * nape / temple hairline: soft stippled root transition
  * every gutter texel takes the colour of its nearest island texel (all maps); the pack leaves at least
    16 px of gutter on each side of every island, checked here
"""
import io
import json
import os
import struct
import sys
import time

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial import cKDTree

N = 4096
src_glb, rig_dir = sys.argv[1], sys.argv[2]
t_start = time.time()
D = np.load(os.path.join(rig_dir, "bake_data.npz"))
tri_v, P = D["tri_vert"], D["pos"].astype(np.float64)
UVn = D["uv"].astype(np.float64).copy()           # Blender convention (v up)
UVs = D["uv_src"].astype(np.float64).copy()
kind = D["kind"]
LN = D["loop_normal"].astype(np.float64)
aux_a, aux_b = D["aux_a"], D["aux_b"]
ear_tri = D["ear_left"] | D["ear_right"]
studs = D["studs"].astype(np.float64)
X_MID, HALF_W, MOUTH_CZ = D["mouth"].astype(np.float64)
EYES = json.load(open(os.path.join(rig_dir, "eyes.json")))["eyes"]
K_ORIG, K_FILL, K_CAV, K_TEETH, K_CAP = 0, 1, 2, 3, 4
T = len(tri_v)


def log(msg):
    print(f"[{time.time() - t_start:6.1f}s] {msg}", flush=True)


# ------------------------------------------------------------------------------- GLB helpers
def read_glb(path):
    data = open(path, "rb").read()
    jl = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20:20 + jl])
    b0 = 20 + jl + 8
    blen = struct.unpack_from("<I", data, 20 + jl)[0]
    return gltf, data[b0:b0 + blen]


def glb_image(gltf, binc, tex_index):
    img = gltf["images"][gltf["textures"][tex_index]["source"]]
    v = gltf["bufferViews"][img["bufferView"]]
    o = v.get("byteOffset", 0)
    return Image.open(io.BytesIO(binc[o:o + v["byteLength"]]))


def write_glb(path, gltf, binc, replace):
    """Rewrite the GLB with image bytes replaced (by image name); bufferViews re-laid out, 4-byte aligned."""
    views = gltf["bufferViews"]
    img_view = {gltf["images"][i]["bufferView"]: gltf["images"][i]["name"] for i in range(len(gltf["images"]))}
    out = bytearray()
    for vi, v in enumerate(views):
        o = v.get("byteOffset", 0)
        chunk = replace[img_view[vi]] if vi in img_view else binc[o:o + v["byteLength"]]
        while len(out) % 4:
            out.append(0)
        v["byteOffset"] = len(out)
        v["byteLength"] = len(chunk)
        out += chunk
    while len(out) % 4:
        out.append(0)
    gltf["buffers"][0]["byteLength"] = len(out)
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(out)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, total))
        fh.write(struct.pack("<I4s", len(js), b"JSON") + js)
        fh.write(struct.pack("<I4s", len(out), b"BIN\0") + bytes(out))


# ------------------------------------------------ the GLB's own triangles and UVs are the truth
# The atlas is rasterised from the exact TEXCOORD_0 of the GLB it is written into; every GLB triangle is
# matched to its build triangle (same corner positions) for the source UV, kind, normals and aux data.
def glb_accessor(gltf, binc, i):
    a = gltf["accessors"][i]
    v = gltf["bufferViews"][a["bufferView"]]
    nc = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
    dt = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}[a["componentType"]]
    size = np.dtype(dt).itemsize * nc
    st = v.get("byteStride") or size
    off = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    raw = np.frombuffer(binc, np.uint8, count=st * (a["count"] - 1) + size, offset=off)
    return np.lib.stride_tricks.as_strided(raw, (a["count"], size), (st, 1)).copy().view(dt).reshape(a["count"], nc)


_g, _b = read_glb(os.path.join(rig_dir, "avatar_core.glb"))
_pr = _g["meshes"][0]["primitives"][0]
_gp = glb_accessor(_g, _b, _pr["attributes"]["POSITION"]).astype(np.float64)
GP = np.stack([_gp[:, 0], -_gp[:, 2], _gp[:, 1]], 1)                 # glTF -> Blender coordinates
_gu = glb_accessor(_g, _b, _pr["attributes"]["TEXCOORD_0"]).astype(np.float64)
GUV = np.stack([_gu[:, 0], 1.0 - _gu[:, 1]], 1)                      # glTF v down -> Blender v up
GT = glb_accessor(_g, _b, _pr["indices"]).reshape(-1, 3).astype(np.int64)
PC = P[tri_v]
d_, tmatch = cKDTree(PC.mean(1)).query(GP[GT].mean(1))
assert d_.max() < 1e-5 and len(GT) == T, f"GLB / build triangles differ (max {d_.max():.2e}, {len(GT)} vs {T})"
cd_ = np.linalg.norm(GP[GT][:, :, None, :] - PC[tmatch][:, None, :, :], axis=3)     # (T, glb corner, build corner)
perm = cd_.argmin(2)
assert np.take_along_axis(cd_, perm[:, :, None], 2).max() < 1e-5
rows = tmatch[:, None]
UVs = UVs[rows, perm]
LN = LN[rows, perm]
kind = kind[tmatch]
ear_tri = ear_tri[tmatch]
aux_a_v = np.zeros(len(GP), np.float32)
aux_b_v = np.zeros(len(GP), np.float32)
aux_a_v[GT] = aux_a[tri_v[rows, perm]]
aux_b_v[GT] = aux_b[tri_v[rows, perm]]
aux_a, aux_b = aux_a_v, aux_b_v
P, tri_v, UVn = GP, GT, GUV[GT]
uv_dev = np.abs(UVn - D["uv"][rows, perm]).max()
log(f"GLB triangles matched to the build: {T}; GLB vs build UV max difference {uv_dev:.5f}")

# -------------------------------------------------------------------------- source maps
sg, sbin = read_glb(src_glb)
smat = sg["materials"][0]
src_base = np.asarray(glb_image(sg, sbin, smat["pbrMetallicRoughness"]["baseColorTexture"]["index"]).convert("RGB"), np.float32) / 255
src_mr = np.asarray(glb_image(sg, sbin, smat["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"]).convert("RGB"), np.float32) / 255
src_nrm = np.asarray(glb_image(sg, sbin, smat["normalTexture"]["index"]).convert("RGB"), np.float32) / 255
src_mr = np.asarray(Image.fromarray((src_mr * 255).astype(np.uint8)).resize((N, N), Image.BICUBIC), np.float32) / 255
assert src_base.shape[:2] == (N, N) and src_nrm.shape[:2] == (N, N)
log("source maps loaded")


# --------------------------------------------------------------------------- rasteriser
def rasterise(uv_px, tris_mask=None):
    """Conservative rasteriser. uv_px: (T, 3, 2) pixel coords (x right, y down, texel centres at +0.5).
    Returns tri id map (-1 empty), barycentrics (N, N, 3), inside score (px, >= 0 inside)."""
    tid = np.full((N, N), -1, np.int32)
    best = np.full((N, N), -1e9, np.float32)
    bary = np.zeros((N, N, 3), np.float32)
    idx = range(T) if tris_mask is None else np.flatnonzero(tris_mask)
    for t in idx:
        a, b, c = uv_px[t]
        x0, y0 = np.floor(np.minimum(np.minimum(a, b), c) - 1.0).astype(int)
        x1, y1 = np.ceil(np.maximum(np.maximum(a, b), c) + 1.0).astype(int)
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, N - 1), min(y1, N - 1)
        if x1 < x0 or y1 < y0:
            continue
        xs, ys = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(den) < 1e-12:
            continue
        l1 = ((b[1] - c[1]) * (xs - c[0]) + (c[0] - b[0]) * (ys - c[1])) / den
        l2 = ((c[1] - a[1]) * (xs - c[0]) + (a[0] - c[0]) * (ys - c[1])) / den
        l3 = 1.0 - l1 - l2
        area2 = abs(den)
        el = [np.hypot(*(b - c)), np.hypot(*(c - a)), np.hypot(*(a - b))]
        dist = np.minimum(np.minimum(l1 * area2 / max(el[0], 1e-9), l2 * area2 / max(el[1], 1e-9)),
                          l3 * area2 / max(el[2], 1e-9))
        m = dist > -0.75
        if not m.any():
            continue
        yy, xx = (ys[m] - 0.5).astype(int), (xs[m] - 0.5).astype(int)
        sc = dist[m].astype(np.float32)
        win = sc > best[yy, xx]
        yy, xx, sc = yy[win], xx[win], sc[win]
        L = np.stack([l1[m][win], l2[m][win], l3[m][win]], 1)
        L = np.clip(L, 0.0, None)
        L /= L.sum(1, keepdims=True)
        best[yy, xx] = sc
        tid[yy, xx] = t
        bary[yy, xx] = L
    return tid, bary, best


def to_px(uv):
    """Blender UV (v up) -> pixel coords in a top-down image."""
    return np.stack([uv[..., 0] * N, (1.0 - uv[..., 1]) * N], -1)


# ---------------------------------------------------- 1. source maps: gutter fill (no black void)
orig = kind == K_ORIG
src_tid, _, src_score = rasterise(to_px(UVs), orig)
src_cov = src_tid >= 0
_, (iy, ix) = ndimage.distance_transform_edt(~src_cov, return_indices=True)
for img in (src_base, src_mr, src_nrm):
    img[:] = img[iy, ix]
log(f"source gutters filled ({100 * (1 - src_cov.mean()):.1f} % of the source atlas was unmapped)")

# ------------------------------------------------------------ 2. new atlas rasterisation
tid, bary, score = rasterise(to_px(UVn))
cov = tid >= 0
log(f"new atlas rasterised: {cov.mean() * 100:.1f} % covered")

# islands (UV-connected triangles) for the margin check
weld = np.unique(np.round(P, 6), axis=0, return_inverse=True)[1].ravel()
parent = np.arange(T)


def find(i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


corner_key = {}
for t in range(T):
    for k in range(3):
        key = (weld[tri_v[t, k]], round(UVn[t, k, 0], 6), round(UVn[t, k, 1], 6))
        o = corner_key.setdefault(key, t)
        ra, rb = find(o), find(t)
        if ra != rb:
            parent[ra] = rb
island = np.array([find(t) for t in range(T)])
n_islands = len(np.unique(island))
isl_map = np.where(cov, island[np.maximum(tid, 0)], -1)
inside = score >= 0.0
dist_empty, (ny, nx) = ndimage.distance_transform_edt(~cov, return_indices=True)
owner = isl_map[ny, nx]
# Voronoi boundaries between different islands' gutter cells: half the gap there
diff = np.zeros_like(cov)
diff[:, 1:] |= owner[:, 1:] != owner[:, :-1]
diff[1:, :] |= owner[1:, :] != owner[:-1, :]
half_gap = dist_empty[diff & ~cov]
min_margin = float(half_gap.min()) if half_gap.size else float("inf")
cy_, cx_ = np.nonzero(cov)
border = int(min(cx_.min(), cy_.min(), N - 1 - cx_.max(), N - 1 - cy_.max()))
# overlap: two islands claiming texels well inside both
log(f"islands {n_islands}; minimum gutter per island side {min_margin:.1f} px; atlas border {border} px")
assert min_margin >= 16.0, "UV pack margin below 16 px per island side"
assert border >= 16, "island closer than 16 px to the atlas border"

# per-texel attributes
ys_, xs_ = np.nonzero(cov)
tt = tid[ys_, xs_]
bb = bary[ys_, xs_].astype(np.float64)
pos = np.einsum("nk,nkd->nd", bb, P[tri_v[tt]])
nrm = np.einsum("nk,nkd->nd", bb, LN[tt])
nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-12
kt = kind[tt]
log(f"{len(tt)} covered texels")

# ------------------------------------------------------------------ 3. transfer source data
def frame(Pt, UVt):
    """Per-triangle tangent frame columns (dP/du, dP/dv, n) for UVs in Blender convention (v up)."""
    e1, e2 = Pt[:, 1] - Pt[:, 0], Pt[:, 2] - Pt[:, 0]
    d1, d2 = UVt[:, 1] - UVt[:, 0], UVt[:, 2] - UVt[:, 0]
    det = d1[:, 0] * d2[:, 1] - d2[:, 0] * d1[:, 1]
    det = np.where(np.abs(det) < 1e-14, 1e-14, det)
    dpdu = (e1 * d2[:, 1:2] - e2 * d1[:, 1:2]) / det[:, None]
    dpdv = (e2 * d1[:, 0:1] - e1 * d2[:, 0:1]) / det[:, None]
    n = np.cross(e1, e2)
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-20
    return dpdu, dpdv, n


Pt = P[tri_v]


def corner_angles(Pt):
    out = np.zeros((len(Pt), 3))
    for k in range(3):
        a = Pt[:, (k + 1) % 3] - Pt[:, k]
        b = Pt[:, (k + 2) % 3] - Pt[:, k]
        out[:, k] = np.arccos(np.clip(np.einsum("ij,ij->i", a, b) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1) + 1e-20), -1, 1))
    return out


CANG = corner_angles(Pt)


def smooth_frames(UVt):
    """Per-corner tangent / bitangent, MikkTSpace style: face dP/du, dP/dv (normalised) accumulated with
    corner-angle weights over every corner sharing position, UV and handedness, so the frame is smooth
    inside an island exactly like the renderer's interpolated TANGENT."""
    dpdu, dpdv, _ = frame(Pt, UVt)
    e1, e2 = UVt[:, 1] - UVt[:, 0], UVt[:, 2] - UVt[:, 0]
    det = e1[:, 0] * e2[:, 1] - e2[:, 0] * e1[:, 1]
    valid = np.abs(det) > 1e-12
    tu = dpdu / (np.linalg.norm(dpdu, axis=1, keepdims=True) + 1e-20)
    tv = dpdv / (np.linalg.norm(dpdv, axis=1, keepdims=True) + 1e-20)
    keys = np.stack([np.repeat(weld[tri_v][:, :, None], 1, 2)[:, :, 0],
                     np.round(UVt[:, :, 0] * 1e6).astype(np.int64), np.round(UVt[:, :, 1] * 1e6).astype(np.int64),
                     np.repeat(np.sign(det)[:, None], 3, 1).astype(np.int64)], -1).reshape(-1, 4)
    _, kid = np.unique(keys, axis=0, return_inverse=True)
    kid = kid.ravel()
    w = (CANG * valid[:, None]).reshape(-1)
    accT = np.zeros((kid.max() + 1, 3))
    accB = np.zeros((kid.max() + 1, 3))
    np.add.at(accT, kid, np.repeat(tu, 3, 0) * w[:, None])
    np.add.at(accB, kid, np.repeat(tv, 3, 0) * w[:, None])
    return accT[kid].reshape(-1, 3, 3), accB[kid].reshape(-1, 3, 3), np.sign(det)


src_Tc, src_Bc, _ = smooth_frames(UVs)
new_Tc, new_Bc, _ = smooth_frames(UVn)


def sample(img, uv_blender):
    """Bicubic sample of a top-down image at Blender UVs (v up)."""
    x = uv_blender[:, 0] * N - 0.5
    y = (1.0 - uv_blender[:, 1]) * N - 0.5
    return np.stack([ndimage.map_coordinates(img[..., c], [y, x], order=3, mode="nearest") for c in range(img.shape[2])], 1)


base = np.zeros((len(tt), 3))
rough = np.full(len(tt), 0.56)
nts = np.tile([0.0, 0.0, 1.0], (len(tt), 1))
o = kt == K_ORIG
suv = np.einsum("nk,nkd->nd", bb[o], UVs[tt[o]])
base[o] = np.clip(sample(src_base, suv), 0, 1)
rough[o] = np.clip(sample(src_mr, suv)[:, 1], 0, 1)
n_src = sample(src_nrm, suv) * 2.0 - 1.0
# tangent space (source frame) -> world -> tangent space (new frame), both frames interpolated per
# texel and Gram-Schmidt orthonormalised against the interpolated vertex normal, as the renderer does.
to = tt[o]
Nn = nrm[o]
bo = bb[o]


def ortho(Tv, Bv, Nv):
    Tv = Tv - Nv * np.einsum("ij,ij->i", Tv, Nv)[:, None]
    Tv /= np.linalg.norm(Tv, axis=1, keepdims=True) + 1e-20
    hand = np.sign(np.einsum("ij,ij->i", np.cross(Nv, Tv), Bv))
    hand[hand == 0] = 1.0
    Bv = np.cross(Nv, Tv) * hand[:, None]
    return Tv, Bv


sT, sB = ortho(np.einsum("nk,nkd->nd", bo, src_Tc[to]), np.einsum("nk,nkd->nd", bo, src_Bc[to]), Nn)
tT, tB = ortho(np.einsum("nk,nkd->nd", bo, new_Tc[to]), np.einsum("nk,nkd->nd", bo, new_Bc[to]), Nn)
world = sT * n_src[:, 0:1] + sB * n_src[:, 1:2] + Nn * n_src[:, 2:3]
nts[o] = np.stack([np.einsum("ij,ij->i", world, tT), np.einsum("ij,ij->i", world, tB),
                   np.einsum("ij,ij->i", world, Nn)], 1)
nts /= np.linalg.norm(nts, axis=1, keepdims=True) + 1e-12
log("source colour / roughness / normals transferred")


# --------------------------------------------------------------- 4. classification + repairs
def lum(c):
    return c.max(1)


def sat(c):
    mx, mn = c.max(1), c.min(1)
    return (mx - mn) / (mx + 1e-6)


def is_hair_col(c):
    return (c.max(1) < 0.16) | ((c[:, 2] > c[:, 0] + 0.08) & (c.max(1) < 0.55))


# triangle class from the source colour at its centre: hair or skin
tri_cls = np.zeros(T, np.int8) - 1
cen = UVs[orig].mean(1)
tri_cls[orig] = is_hair_col(sample(src_base, cen)).astype(np.int8)
# triangle adjacency on welded positions
edge_tris = {}
for t in np.flatnonzero(orig):
    vs = weld[tri_v[t]]
    for k in range(3):
        a, b = sorted((vs[k], vs[(k + 1) % 3]))
        edge_tris.setdefault((a, b), []).append(t)
nbrs = [[] for _ in range(T)]
for ts in edge_tris.values():
    if len(ts) == 2:
        nbrs[ts[0]].append(ts[1])
        nbrs[ts[1]].append(ts[0])
# small same-class patches enclosed by the other class, on the ears and the head side only (the face's
# eyebrows, lashes and irises are legitimately dark / blue small patches)
tri_c = Pt.mean(1)
side_zone = (np.abs(tri_c[:, 0]) > 0.20) & (tri_c[:, 1] > -0.30) & (tri_c[:, 2] > -0.10)
seen = np.zeros(T, bool)
flip_tri = np.zeros(T, bool)
for t0 in np.flatnonzero(orig & side_zone):
    if seen[t0]:
        continue
    comp, stack = [t0], [t0]
    seen[t0] = True
    while stack:
        t = stack.pop()
        for u in nbrs[t]:
            if not seen[u] and tri_cls[u] == tri_cls[t0]:
                seen[u] = True
                comp.append(u)
                stack.append(u)
    area = sum(np.linalg.norm(np.cross(Pt[t, 1] - Pt[t, 0], Pt[t, 2] - Pt[t, 0])) / 2 for t in comp)
    if len(comp) <= 40 and area < 6e-4:
        flip_tri[comp] = True
log(f"mismatched hair/skin patches on the ears and head sides: {int(flip_tri.sum())} triangles")

# texels to repaint, by reason
repaint = np.zeros(len(tt), bool)
repaint |= flip_tri[tt]
target_cls = np.where(flip_tri[tt], 1 - tri_cls[tt], 0)
# Island-local majority filter (31 x 31 texels; islands are >= 76 px apart so a window never reaches a
# neighbouring island): skin-coloured / grey blocks inside hair (the shards behind the right ear, grey
# patches on strands) become hair; hair-coloured blotches inside ear skin become skin. The real hairline
# (mixed neighbourhood) is untouched, and the face (brows, lashes, eyes, lips) is excluded.
cls_map = np.zeros((N, N), np.float32)
cov_map = np.zeros((N, N), np.float32)
hair_now = is_hair_col(base)
cls_map[ys_[o], xs_[o]] = hair_now[o]
cov_map[ys_[o], xs_[o]] = 1.0
frac = ndimage.uniform_filter(cls_map, 31) / np.maximum(ndimage.uniform_filter(cov_map, 31), 1e-6)
frac_t = frac[ys_, xs_]
face_zone = (((pos[:, 0] - 0.03) / 0.21) ** 2 + ((pos[:, 1] + 0.40) / 0.10) ** 2 + ((pos[:, 2] - 0.15) / 0.30) ** 2) < 1.0
ear_zone = ear_tri[tt]
to_hair = o & ~hair_now & (frac_t > 0.85) & ~face_zone
to_skin = o & hair_now & (frac_t < 0.15) & ear_zone
repaint |= to_hair | to_skin
target_cls = np.where(to_hair, 1, np.where(to_skin, 0, target_cls))
log(f"majority filter: {int(to_hair.sum())} texels -> hair, {int(to_skin.sum())} texels -> skin")
# Same-surface 3D vote on the head sides (ears, behind the ears, sideburns, temples; the eyes are inside
# |x| < 0.27): neighbours within 12 mm on a similarly facing surface (feature = position + 8 mm x normal).
# Skin blocks painted on the hair behind the ear rim become hair, hair specks on the ear skin become skin.
side = o & (np.abs(pos[:, 0]) > 0.27) & (pos[:, 2] > -0.12)
feat = np.hstack([pos, nrm * 0.008])
pool_i = np.flatnonzero(side)[::4]
hair_pool = pool_i[hair_now[pool_i]]
skin_pool = pool_i[~hair_now[pool_i]]
q = np.flatnonzero(side)
nh = cKDTree(feat[hair_pool]).query_ball_point(feat[q], 0.012, return_length=True)
ns = cKDTree(feat[skin_pool]).query_ball_point(feat[q], 0.012, return_length=True)
fh = nh / np.maximum(nh + ns, 1)
v_hair = np.zeros(len(tt), bool)
v_skin = np.zeros(len(tt), bool)
v_hair[q] = ~hair_now[q] & (fh > 0.80) & (nh + ns > 20)
v_skin[q] = hair_now[q] & (fh < 0.20) & (nh + ns > 20)
repaint |= v_hair | v_skin
target_cls = np.where(v_hair, 1, np.where(v_skin, 0, target_cls))
log(f"same-surface vote on the head sides: {int(v_hair.sum())} texels -> hair, {int(v_skin.sum())} texels -> skin")
# Texel blobs: small hair-coloured blobs inside ear skin (dark specks on the helix) and small skin-coloured
# blobs inside the hair on the head sides (shards behind the ear rim), each mostly enclosed (> 80 % of its
# 2-texel border) by the other class, are flipped. 8-connected components in the atlas.
cls_img = np.full((N, N), -1, np.int8)
cls_img[ys_[o], xs_[o]] = hair_now[o].astype(np.int8)
ear_img = np.zeros((N, N), bool)
ear_img[ys_[o & ear_zone], xs_[o & ear_zone]] = True
side_img = np.zeros((N, N), bool)
side_img[ys_[side], xs_[side]] = True
flip_img = np.full((N, N), -1, np.int8)
blob_n = {0: 0, 1: 0}
for cls_from, zone_img, max_size in ((1, ear_img, 250), (0, side_img, 900)):
    lab, nlab = ndimage.label((cls_img == cls_from) & zone_img, structure=np.ones((3, 3)))
    if nlab == 0:
        continue
    sizes = ndimage.sum(np.ones_like(lab), lab, index=np.arange(1, nlab + 1))
    objs = ndimage.find_objects(lab)
    for li, sl in enumerate(objs, start=1):
        if sl is None or sizes[li - 1] > max_size:
            continue
        y0, y1 = max(sl[0].start - 3, 0), min(sl[0].stop + 3, N)
        x0, x1 = max(sl[1].start - 3, 0), min(sl[1].stop + 3, N)
        blob = lab[y0:y1, x0:x1] == li
        ring = ndimage.binary_dilation(blob, iterations=2) & ~blob
        rc = cls_img[y0:y1, x0:x1][ring]
        rc = rc[rc >= 0]
        if rc.size and (rc == 1 - cls_from).mean() > 0.80:
            flip_img[y0:y1, x0:x1][blob] = 1 - cls_from
            blob_n[cls_from] += 1
fl = flip_img[ys_, xs_]
v_blob = o & (fl >= 0) & ~repaint
repaint |= v_blob
target_cls = np.where(v_blob, fl, target_cls)
log(f"texel blobs: {blob_n[1]} hair specks on the ears -> skin, {blob_n[0]} skin shards in the hair -> hair "
    f"({int(v_blob.sum())} texels)")
# Per-triangle majority on the ears and head sides (outside the face): a triangle whose texels are >= 75 %
# one class gets its minority texels repainted (specks on the helix, skin shards inside hair triangles);
# genuinely mixed hairline triangles keep their painted boundary.
cur_hair = hair_now.copy()
cur_hair[repaint & (target_cls == 1)] = True
cur_hair[repaint & (target_cls == 0)] = False
tz = o & ~face_zone & ((np.abs(pos[:, 0]) > 0.20) | (pos[:, 1] > -0.10) | ear_zone)
cnt_all = np.bincount(tt[tz], minlength=T).astype(float)
cnt_hair = np.bincount(tt[tz], weights=cur_hair[tz].astype(float), minlength=T)
tri_frac = np.where(cnt_all > 0, cnt_hair / np.maximum(cnt_all, 1), 0.5)
f_t = tri_frac[tt]
m_hair = tz & ~cur_hair & (f_t >= 0.75) & ~repaint
m_skin = tz & cur_hair & (f_t <= 0.25) & ~repaint
repaint |= m_hair | m_skin
target_cls = np.where(m_hair, 1, np.where(m_skin, 0, target_cls))
log(f"triangle majority: {int(m_hair.sum())} texels -> hair, {int(m_skin.sum())} texels -> skin")
# Skin specks (bright or dark single spots, e.g. on the neck): skin texels deviating from the median of
# their 40 nearest skin neighbours by more than 0.10 in any channel; the face features are excluded.
sk = o & ~hair_now & ~face_zone & ~repaint
sk_i = np.flatnonzero(sk)
pool = sk_i[::3]
_, jj = cKDTree(pos[pool]).query(pos[sk_i], k=40)
med = np.median(base[pool][jj], axis=1)
speck = np.zeros(len(tt), bool)
dev = np.abs(base[sk_i] - med).max(1)
near_lobe = np.min(np.linalg.norm(pos[sk_i][:, None, :] - studs[None, :, :], axis=2), axis=1) < 0.06
speck[sk_i] = dev > np.where(near_lobe, 0.06, 0.10)       # stricter around the lobes: old crust ring
repaint |= speck
target_cls = np.where(speck, 0, target_cls)
log(f"skin specks: {int(speck.sum())} texels")
# earring crust left on the lobes: grey / silver texels (desaturated, not dark hair) within 4.5 cm of the
# stud centres -> lobe skin
for c in studs:
    near = np.linalg.norm(pos - c, axis=1) < 0.045
    crust = near & o & (sat(base) < 0.30) & (lum(base) > 0.22) & ~hair_now
    repaint |= crust
    target_cls = np.where(crust, 0, target_cls)
if os.environ.get("HEAD_TEX_DEBUG"):
    np.savez(os.environ["HEAD_TEX_DEBUG"], pos=pos, repaint=repaint, target=target_cls, flip=flip_tri[tt], to_hair=to_hair,
             v_hair=v_hair, v_blob=v_blob, m_hair=m_hair, face=face_zone, kt=kt)
fill = (kt == K_FILL) | repaint
good = o & ~repaint
good_cls = is_hair_col(base).astype(np.int8)
log(f"texels to inpaint: {int(fill.sum())} (fills {int((kt == K_FILL).sum())}, repairs {int(repaint.sum())})")

# inpaint from the nearest correct surface in 3D (inverse-distance weighted, k = 16), per class
fill_cls = np.where(kt == K_FILL, -1, target_cls)
for cls in (-1, 0, 1):
    sel = fill & (fill_cls == cls)
    if not sel.any():
        continue
    pool = good if cls == -1 else good & (good_cls == cls)
    pidx = np.flatnonzero(pool)[::2]
    tree = cKDTree(pos[pidx])
    d, j = tree.query(pos[sel], k=16)
    w = 1.0 / (d + 1e-4)
    w /= w.sum(1, keepdims=True)
    src_i = pidx[j]
    base[sel] = np.einsum("nk,nkc->nc", w, base[src_i])
    rough[sel] = np.einsum("nk,nk->n", w, rough[src_i])
    nts[sel] = [0.0, 0.0, 1.0]
log("inpainting done")

# ----------------------------------------- 4b. ear roots by geometry (ear_gates.py, both ears)
# The source paints skin chips and a sawtooth hair/skin edge along the back of the helix and the ear root,
# and dark marks / grey specks on the helix; the colour passes above keep the ones that touch the ear.
# Inside each ear's zone only (ear_gates.ZONE_R around the ear rim):
#   * the ear core (connected surface standing out from a fitted skull, ear_gates.ear_segment) is skin:
#     hair-coloured texels and thin dark / grey specks (> 0.04 off the local skin median) are repainted from ear skin
#   * the root band (within ROOT_BAND of the ear): hair vs skin is the same-surface Gaussian majority
#     (sigma EAR_SIGMA; feature = position + 8 mm x normal), so chips and sawtooth smaller than about two
#     sigma disappear and the painted boundary stays where it was, only smooth; texels that disagree are
#     repainted from the nearest same-class texels and a ~1 mm band across the boundary blends the two.
# Runs after the inpaint above with its own pools, so no texel outside the two zones changes (the stipple
# below keeps its old hair pool except for the texels changed here).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ear_gates as EG                                                     # noqa: E402

ROOT_BAND = EG.ROOT_BAND
EAR_SIGMA = 3 * EG.MM
ear_side_tri = {"right": D["ear_right"][tmatch], "left": D["ear_left"][tmatch]}
ear_changed = np.zeros(len(tt), bool)
ear_hair_before = np.zeros(len(tt), bool)
ear_zone_any = np.zeros(len(tt), bool)
feat_e = np.hstack([pos, nrm * 0.008])
# hairline notches (below): atlas index of each texel, and each gutter texel's nearest covered texel
LUMW = np.array([0.2126, 0.7152, 0.0722])
NOTCH_R, NOTCH_TH, NOTCH_GROW, NOTCH_DL = 8, 0.04, 6, 0.03
tex_idx = np.full((N, N), -1, np.int64)
tex_idx[ys_, xs_] = np.arange(len(tt))
_, (near_y, near_x) = ndimage.distance_transform_edt(~cov, return_indices=True)
_yy, _xx = np.mgrid[-NOTCH_R:NOTCH_R + 1, -NOTCH_R:NOTCH_R + 1]
notch_fp = _yy ** 2 + _xx ** 2 <= NOTCH_R ** 2


def ear_idw(pool_i, sel, k=16, flow=False):
    """Inverse-distance fill from pool texels. flow=True (hair): vertical distance counts 0.3x, so the
    fill samples along the strands (they run downward behind the ears) and keeps the strand pattern."""
    sc = np.array([1.0, 1.0, 0.3]) if flow else np.ones(3)
    d, j = cKDTree(pos[pool_i] * sc).query(pos[sel] * sc, k=k)
    wgt = 1.0 / (d + 1e-4)
    wgt /= wgt.sum(1, keepdims=True)
    return np.einsum("nk,nkc->nc", wgt, base[pool_i[j]]), np.einsum("nk,nk->n", wgt, rough[pool_i[j]])


for side, sgn in (("right", -1.0), ("left", 1.0)):
    c = EG.ear_centre(P, tri_v, ear_side_tri[side], sgn)
    zone, ear_w, _ = EG.texel_classes(P, tri_v, tt, bb, pos, c, sgn)
    _, ear_v = EG.ear_segment(P, tri_v, c, sgn)
    zone &= o
    ear_zone_any |= zone
    hair_c = is_hair_col(base)
    d_ear = np.full(len(tt), np.inf)
    zi = np.flatnonzero(zone)
    d_ear[zi] = cKDTree(P[ear_v]).query(pos[zi])[0]
    core = zone & (ear_w == 1.0)
    root = zone & (d_ear < ROOT_BAND) & ~core
    ext = zone & (d_ear < ROOT_BAND + 3 * EAR_SIGMA)
    # same-surface Gaussian hair share (core counts as skin)
    pool = np.flatnonzero(ext)[::5]
    vote = (hair_c & ~core)[pool].astype(np.float64)
    ri = np.flatnonzero(root)
    dd, jj = cKDTree(feat_e[pool]).query(feat_e[ri], k=320, distance_upper_bound=3 * EAR_SIGMA)
    ok = np.isfinite(dd)
    gw = np.where(ok, np.exp(-0.5 * (np.where(ok, dd, 0) / EAR_SIGMA) ** 2), 0.0)
    share = np.full(len(tt), np.nan)
    share[ri] = (gw * vote[np.where(ok, jj, 0)]).sum(1) / np.maximum(gw.sum(1), 1e-9)
    share[core] = 0.0
    lo_s, hi_s = 0.45, 0.55
    to_hair = root & (share >= hi_s) & ~hair_c
    to_skin = root & (share <= lo_s) & hair_c
    blend = root & (share > lo_s) & (share < hi_s)
    # ear core: hair-coloured texels, and thin specks off the local ear-skin median (grey dots, dark lines)
    ci = np.flatnonzero(core & ~hair_c)
    cpool = ci[::3]
    _, kj = cKDTree(pos[cpool]).query(pos[ci], k=60)
    med = np.median(base[cpool][kj], axis=1)
    speck_e = np.zeros(len(tt), bool)
    speck_e[ci] = np.abs(base[ci] - med).max(1) > 0.04
    marks = core & (hair_c | speck_e)
    # fill hair from well inside the hair (vote >= 0.8): the hair right at the ear root is painted almost
    # black (baked shading) and averaging it left round black blobs along the edge
    hair_pool = np.flatnonzero(ext & hair_c & ~core & (np.nan_to_num(share, nan=1.0) >= 0.8))
    skin_pool = np.flatnonzero(ext & ~hair_c & ~speck_e & ((share <= lo_s) | core) & ~np.isnan(share) | (core & ~hair_c & ~speck_e))
    changed = to_hair | to_skin | blend | marks
    ear_hair_before[changed] = hair_c[changed]
    new_base, new_rough = base.copy(), rough.copy()
    if to_hair.any():
        new_base[to_hair], new_rough[to_hair] = ear_idw(hair_pool, to_hair, k=6, flow=True)
    sk = to_skin | marks
    if sk.any():
        new_base[sk], new_rough[sk] = ear_idw(skin_pool, sk)
    if blend.any():
        hb, hr = ear_idw(hair_pool, blend, k=6, flow=True)
        sb, sr = ear_idw(skin_pool, blend)
        t_ = ((share[blend] - lo_s) / (hi_s - lo_s))
        new_base[blend] = sb * (1 - t_)[:, None] + hb * t_[:, None]
        new_rough[blend] = sr * (1 - t_) + hr * t_
    # island-edge texels next to the ear core: the rasteriser can give an edge texel to a neighbouring
    # triangle that is not ear, so it kept its dark paint and texture filtering smears it into the helix
    # (the notch at the top of the right helix); hair-coloured texels within 2 atlas px of the core -> skin
    core_img = np.zeros((N, N), bool)
    core_img[ys_[core], xs_[core]] = True
    near_core = ndimage.binary_dilation(core_img, iterations=2)[ys_, xs_]
    seam = zone & ~core & near_core & is_hair_col(new_base) & ~changed
    if seam.any():
        new_base[seam], new_rough[seam] = ear_idw(skin_pool, seam)
    ear_hair_before[seam] = hair_c[seam]                 # class before this pass, for the stipple pool
    changed |= seam
    base, rough = new_base, new_rough
    # hairline notches: the Meshy bake painted a few small patches skin inside the hair at the hairline (a
    # whole quad behind the lower right ear). The vote above keeps them because most of their neighbours are
    # skin; what marks them is that they are brighter than everything around them. Atlas white top-hat
    # (luminance minus a grey opening of radius NOTCH_R px) on skin texels of the root band within 1.5 mm of
    # hair; components of 15..800 texels are grown over the rest of the bright patch (luminance above the
    # darker half of their ring + NOTCH_DL) and refilled by inverse distance from the 3 px ring around them,
    # so the root shadow runs straight through.
    hair_n = is_hair_col(base)
    Limg = np.zeros((N, N), np.float32)
    Limg[ys_, xs_] = base @ LUMW
    Limg = Limg[near_y, near_x]
    tophat = Limg - ndimage.grey_opening(Limg, footprint=notch_fp)
    hi_i = np.flatnonzero(zone & hair_n)
    bi = np.flatnonzero(root)
    dh = np.full(len(tt), np.inf)
    dh[bi] = cKDTree(pos[hi_i]).query(pos[bi])[0]
    band_img = np.zeros((N, N), bool)
    band_img[ys_[root], xs_[root]] = True
    hair_img = np.zeros((N, N), bool)
    hair_img[ys_[hair_n], xs_[hair_n]] = True
    cand = root & ~hair_n & (dh < 1.5 * EG.MM) & (tophat[ys_, xs_] > NOTCH_TH)
    m = np.zeros((N, N), bool)
    m[ys_[cand], xs_[cand]] = True
    lab, nlab = ndimage.label(m, structure=np.ones((3, 3)))
    sizes = ndimage.sum(m, lab, range(1, nlab + 1)) if nlab else np.zeros(0)
    objs = ndimage.find_objects(lab)
    notch = np.zeros(len(tt), bool)
    n_notch = 0
    for k in np.flatnonzero((sizes >= 15) & (sizes <= 800)):
        sl = tuple(slice(max(0, q.start - 20), q.stop + 20) for q in objs[k])
        comp = lab[sl] == k + 1
        ok_px = cov[sl] & (tex_idx[sl] >= 0)
        ring = ndimage.binary_dilation(comp, iterations=6) & ~comp & ok_px
        if hair_img[sl][ring].mean() < 0.15:          # a highlight inside skin, not a patch cut into the hair
            continue
        Lr = Limg[sl][ring]
        ref = np.median(Lr[Lr <= np.median(Lr)])
        for _ in range(NOTCH_GROW):
            comp |= (ndimage.binary_dilation(comp) & ok_px & band_img[sl] & ~hair_img[sl]
                     & (Limg[sl] > ref + NOTCH_DL) & (tophat[sl] > NOTCH_TH / 2.5))
        # one texel more, so the old patch edge does not stay behind as a dotted outline
        comp |= ndimage.binary_dilation(comp) & ok_px & band_img[sl] & ~hair_img[sl]
        ring = ndimage.binary_dilation(comp, iterations=3) & ~comp & ok_px
        ry, rx = np.nonzero(ring)
        cy, cx = np.nonzero(comp)
        ri_ = tex_idx[sl][ry, rx]
        ci_ = tex_idx[sl][cy, cx]
        d, j = cKDTree(np.stack([ry, rx], 1)).query(np.stack([cy, cx], 1), k=min(24, len(ry)))
        d, j = d.reshape(len(cy), -1), j.reshape(len(cy), -1)
        wgt = 1.0 / (d + 0.5)
        wgt /= wgt.sum(1, keepdims=True)
        base[ci_] = np.einsum("nk,nkc->nc", wgt, base[ri_[j]])
        rough[ci_] = np.einsum("nk,nk->n", wgt, rough[ri_[j]])
        notch[ci_] = True
        n_notch += 1
    ear_hair_before[notch & ~changed] = hair_c[notch & ~changed]
    changed |= notch
    nts[changed] = [0.0, 0.0, 1.0]
    ear_changed |= changed
    log(f"ear root {side}: zone {int(zone.sum())} texels (core {int(core.sum())}, root band {int(root.sum())}); "
        f"-> hair {int(to_hair.sum())}, -> skin {int(to_skin.sum())}, core marks/specks {int(marks.sum())}, "
        f"blended {int(blend.sum())}, core-edge texels {int(seam.sum())}, hairline notches {n_notch} "
        f"({int(notch.sum())} texels)")

# ------------------------------------------------------------------ 5. procedural surfaces
ao = np.ones(len(tt))
metal = np.zeros(len(tt))
emis = np.zeros((len(tt), 3))
av = np.einsum("nk,nk->n", bb, aux_a[tri_v[tt]])
bv = np.einsum("nk,nk->n", bb, aux_b[tri_v[tt]])
# oral pocket: dark reddish mucosa at the lips -> near black deep inside; AO 0.22 -> 0
cav = kt == K_CAV
tdep = np.clip(av[cav], 0, 1)
lip_c, mid_c, deep_c = np.array([0.40, 0.14, 0.15]), np.array([0.14, 0.04, 0.045]), np.array([0.012, 0.005, 0.007])
m1 = np.clip(tdep * 2, 0, 1)[:, None]
m2 = np.clip(tdep * 2 - 1, 0, 1)[:, None]
base[cav] = np.where(tdep[:, None] < 0.5, lip_c + (mid_c - lip_c) * m1, mid_c + (deep_c - mid_c) * m2)
ao[cav] = 0.22 * np.clip(1 - tdep / 0.5, 0, 1)
rough[cav] = 0.92
nts[cav] = [0.0, 0.0, 1.0]
# teeth: muted ivory, darker toward the gumline and the lateral teeth, gum pink along the top
tee = kt == K_TEETH
lateral = np.clip(np.abs(av[tee]), 0, 1)
gumv = np.clip(bv[tee], 0, 1)
shade = (0.62 + 0.38 * (1 - gumv)) * (1 - 0.35 * lateral)
ivory = np.array([0.72, 0.69, 0.62])[None, :] * shade[:, None]
gum = np.array([0.36, 0.15, 0.15])
gm = np.clip((gumv - 0.78) / 0.08, 0, 1)[:, None]
base[tee] = ivory * (1 - gm) + gum * gm
ao[tee] = (0.35 + 0.5 * (1 - gumv)) * (1 - 0.3 * lateral)
rough[tee] = 0.55
nts[tee] = [0.0, 0.0, 1.0]
# collar base and its rounded edge: dark neutral
capm = kt == K_CAP
base[capm] = [0.105, 0.098, 0.094]
rough[capm] = 0.85
nts[capm] = [0.0, 0.0, 1.0]
log("procedural surfaces done")


# ------------------------------------------------------------------- 6. roughness (Directive 5)
def ell(c, r):
    q = (pos - np.asarray(c)) / np.asarray(r)
    return np.clip(1.0 - np.sqrt((q * q).sum(1)), 0.0, 1.0)


def sstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


hair_tex = is_hair_col(base)
skin = (kt == K_ORIG) | (kt == K_FILL)
skin_t = skin & ~hair_tex
glossy = np.zeros(len(tt))
eye_l = [e for e in EYES if e["name"] == "left"][0]["centre"]
eye_r = [e for e in EYES if e["name"] == "right"][0]["centre"]
nose_x = 0.5 * (eye_l[0] + eye_r[0])
glossy = np.maximum(glossy, sstep(0.0, 0.6, ell((nose_x, -0.44, 0.19), (0.035, 0.12, 0.085))))     # nose bridge
glossy = np.maximum(glossy, sstep(0.0, 0.6, ell((nose_x, -0.40, 0.47), (0.09, 0.14, 0.07))))      # forehead centre
crease = np.interp(pos[:, 0], [X_MID - HALF_W, X_MID, X_MID + HALF_W], [MOUTH_CZ, MOUTH_CZ, MOUTH_CZ])
lipw = sstep(0.016, 0.006, np.abs(pos[:, 2] - crease)) * sstep(HALF_W * 0.95, HALF_W * 0.55, np.abs(pos[:, 0] - X_MID)) \
    * (pos[:, 1] < -0.30)
glossy = np.maximum(glossy, lipw)                                                                # lip wetline
rough = np.where(skin_t, 0.56 - 0.26 * glossy, rough)
rough = np.where(skin & hair_tex, 0.72, rough)   # matte enough that grazing Fresnel never reads as plastic
log(f"roughness: skin texels {int(skin_t.sum())} (min {rough[skin_t].min():.2f}, max {rough[skin_t].max():.2f}), "
    f"hair {int((skin & hair_tex).sum())} at 0.72")

# --------------------------------------------------------------------- 7. eyes (Directive 4)
GLOW = np.array([0.0, 0.78, 1.0])
LIMBAL = np.array([0.045, 0.085, 0.115])
WETLINE = np.array([0.60, 0.40, 0.36])
eye_info = []
eye_keep = []                                            # per eye, for the style regions (section 11)
for e in EYES:
    cx, cy, cz = e["centre"]
    region = skin & (((pos[:, 0] - cx) / 0.085) ** 2 + ((pos[:, 2] - cz) / 0.040) ** 2 < 1.0) \
        & (pos[:, 1] < cy + 0.05) & (pos[:, 1] > cy - 0.03)
    r_, g_, b_ = base[:, 0], base[:, 1], base[:, 2]
    iris_col = region & (b_ > 0.45) & (b_ > r_ + 0.18) & (b_ > g_ + 0.05)
    ic = pos[iris_col][:, [0, 2]].mean(0)
    d = np.hypot(pos[:, 0] - ic[0], pos[:, 2] - ic[1])
    R = float(np.percentile(d[iris_col], 96))
    sclera = region & (lum(base) > 0.55) & (sat(base) < 0.28) & ~iris_col & (d > R * 0.9)
    eye_white = region & (sclera | (d < R * 1.02))
    # glow: continuous iris strength x soft radial falloff toward the limbus (no thresholded edge)
    strength = np.clip((b_ - np.maximum(r_, g_) - 0.05) / 0.25, 0, 1) * np.clip((b_ - 0.30) / 0.3, 0, 1)
    radial = sstep(R * 1.02, R * 0.72, d)
    glow = region * strength * radial
    # dark limbal ring between iris and sclera
    ring = region * np.exp(-((d - R * 0.97) / (0.10 * R)) ** 2)
    base = base * (1 - 0.70 * ring[:, None]) + LIMBAL * 0.70 * ring[:, None]
    glow *= 1 - 0.85 * ring
    emis = np.maximum(emis, GLOW[None, :] * glow[:, None])
    # wet eye surface: smooth, flat (no normal-map sparkle)
    rough = np.where(eye_white, 0.20, rough)
    nts[eye_white] = [0.0, 0.0, 1.0]
    # lower-lid wetline: a continuous band just below the eye white, tapered at both corners
    ex = pos[eye_white, 0]
    ez = pos[eye_white, 2]
    x0, x1 = np.percentile(ex, 1), np.percentile(ex, 99)
    bins = np.linspace(x0, x1, 48)
    zlow = np.array([np.percentile(ez[(ex >= a) & (ex < b)], 3) if ((ex >= a) & (ex < b)).sum() >= 5 else np.nan
                     for a, b in zip(bins[:-1], bins[1:])])
    xc = 0.5 * (bins[:-1] + bins[1:])
    ok = ~np.isnan(zlow)
    zlow = np.interp(xc, xc[ok], zlow[ok])
    zlow = np.convolve(np.pad(zlow, 3, mode="edge"), np.ones(7) / 7, mode="valid")
    zl = np.interp(pos[:, 0], xc, zlow)
    width = 0.0035
    u = (zl - pos[:, 2]) / width                         # 0 at the eye white's lower edge, 1 at band bottom
    across = np.clip((pos[:, 0] - x0) / (x1 - x0), 0, 1)
    taper = sstep(0.0, 0.18, across) * sstep(1.0, 0.82, across)
    wet = region & ~eye_white & (u > -0.15) & (u < 1.15)
    w = np.where(wet, sstep(-0.15, 0.2, u) * sstep(1.15, 0.7, u) * taper, 0.0)
    base = base * (1 - 0.70 * w[:, None]) + WETLINE * 0.70 * w[:, None]
    wr = np.where(wet, np.exp(-((u - 0.5) / 0.22) ** 2) * taper, 0.0)   # 0.10 only along the band centre
    rough = rough * (1 - wr) + 0.10 * wr
    nts[w > 0.01] = [0.0, 0.0, 1.0]
    eye_info.append((e["name"], ic, R, int(iris_col.sum()), int(sclera.sum()), int((w > 0.5).sum())))
    ri = np.flatnonzero(region)
    eye_keep.append(dict(idx=ri, white=eye_white[ri], d=d[ri], R=R, ic=ic, wet=w[ri],
                         ang=np.arctan2(pos[ri, 2] - ic[1], pos[ri, 0] - ic[0]), centre=(cx, cy, cz)))
for name, ic, R, ni, ns, nw in eye_info:
    log(f"eye {name}: iris centre (x {ic[0]:+.3f}, z {ic[1]:+.3f}), radius {R:.4f}; iris {ni}, sclera {ns}, "
        f"wetline {nw} texels")

# ------------------------------------------------------------- 8. nostrils (Directive 4, D6)
# Inner nostrils: the downward-facing recesses either side of the columella, found from the darkest
# down-facing texels under the nose; painted #1A0E0B with a soft rim, AO lowered, no normal-map detail.
NOSTRIL = np.array([0x1A, 0x0E, 0x0B]) / 255.0
under = skin & (np.abs(pos[:, 0] - nose_x) < 0.09) & (pos[:, 2] > 0.05) & (pos[:, 2] < 0.13) & (pos[:, 1] < -0.34) \
    & (nrm[:, 2] < -0.55)
dark_thr = np.percentile(lum(base[under]), 15)
nost = []
for sgn in (-1, 1):
    side_m = under & (np.sign(pos[:, 0] - nose_x) == sgn) & (lum(base) <= dark_thr)
    c = pos[side_m].mean(0)
    rx = max(0.012, 1.6 * pos[side_m, 0].std())
    ry = max(0.008, 1.6 * pos[side_m, 1].std())
    d = np.sqrt(((pos[:, 0] - c[0]) / rx) ** 2 + ((pos[:, 1] - c[1]) / ry) ** 2 + ((pos[:, 2] - c[2]) / 0.02) ** 2)
    nost.append(np.where(skin, sstep(1.0, 0.45, d) * sstep(-0.30, -0.70, nrm[:, 2]), 0.0))
    log(f"nostril {'right' if sgn < 0 else 'left'}: centre {np.round(c, 3)}, radii x {rx:.3f} y {ry:.3f}")
wn = np.maximum(*nost)
base = base * (1 - 0.92 * wn[:, None]) + NOSTRIL * 0.92 * wn[:, None]
ao = np.minimum(ao, 1.0 - 0.6 * wn)
rough = rough * (1 - wn) + 0.70 * wn
nts[wn > 0.01] = [0.0, 0.0, 1.0]
log(f"nostril cavity texels {int((wn > 0.5).sum())}")

# ------------------------------------------------------ 9. hairline root stipple (Directive 3, D5)
# Nape and behind the ears (back half of the head; not the face, temples or ears): fine follicle dots in an 8 mm band below the hair,
# densest at the hairline and fading out, on a 2-texel 3D cell grid so it is stable under filtering.
hair_fin = is_hair_col(base) & skin
skin_fin = skin & ~hair_fin & ~face_zone & ~ear_zone & (pos[:, 1] > -0.02) & (pos[:, 2] > -0.30) & (pos[:, 2] < 0.30)
# hair pool as before the ear-root pass (same every-second-texel subsample), with the texels that pass
# changed swapped for their new class, so stipple away from the ear roots stays byte-identical
hair_old = hair_fin.copy()
hair_old[ear_changed] = ear_hair_before[ear_changed] & skin[ear_changed]
hpool = np.flatnonzero(hair_old)[::2]
hpool = np.union1d(hpool[~ear_changed[hpool]], np.flatnonzero(hair_fin & ear_changed))
dh, _ = cKDTree(pos[hpool]).query(pos[skin_fin], k=1)
cell = np.floor(pos[skin_fin] / 0.0018).astype(np.int64)
hsh = (cell[:, 0] * 73856093) ^ (cell[:, 1] * 19349663) ^ (cell[:, 2] * 83492791)
rnd = (hsh % 100003) / 100003.0
p_dot = 0.55 * np.clip(1.0 - dh / 0.008, 0, 1) ** 1.6
dots = rnd < p_dot
ROOT = np.array([0.055, 0.045, 0.048])
si = np.flatnonzero(skin_fin)
a_ = np.where(dots, 0.55 * np.clip(1.0 - dh / 0.008, 0.25, 1.0), 0.0)
base[si] = base[si] * (1 - a_[:, None]) + ROOT * a_[:, None]
log(f"hairline stipple: {int(dots.sum())} follicle texels in the band below the hairline")

# ------------------------------------------------------------------ 10. write the atlas
def to_image(vals, fill_value):
    img = np.zeros((N, N, vals.shape[1]), np.float32) + fill_value
    img[ys_, xs_] = vals
    return img[ny, nx]                       # every gutter texel = its nearest island texel


# -------------------------------------------------- 11. style regions (read by apply_style.py)
# The maps above are the default look. A stylesheet recolours them per region, so the regions are saved
# here, gutter-filled like the maps: a label per texel and soft weights where regions blend into skin.
#   label: 1 skin (and painted hair), 2 oral pocket, 3 teeth, 4 collar, 5 iris, 6 sclera
#   hair:  0..1, how much of the texel is hair (1 on hair-coloured texels; on skin within 6 mm of the
#          hair, how far it is darkened from the local skin toward hair: the root shadow and stipple)
#   brow, lash, lip, wet (lower-lid wetline), nostril: 0..1 weights on skin
#   iris_r (distance / iris radius) and iris_a (angle) on the eye regions
L_SKIN, L_CAV, L_TEETH, L_CAP, L_IRIS, L_SCLERA = 1, 2, 3, 4, 5, 6
LUM = np.array([0.2126, 0.7152, 0.0722])
Lb = base @ LUM
hair_s = is_hair_col(base) & skin
label = np.zeros(len(tt), np.uint8)
label[skin] = L_SKIN
label[kt == K_CAV], label[kt == K_TEETH], label[kt == K_CAP] = L_CAV, L_TEETH, L_CAP
w_brow, w_lash, w_lip, w_wet = (np.zeros(len(tt)) for _ in range(4))
iris_r, iris_a = np.zeros(len(tt)), np.zeros(len(tt))
for ek in eye_keep:
    ri = ek["idx"]
    iris = ek["white"] & (ek["d"] < ek["R"] * 1.02)
    label[ri[ek["white"] & ~iris]] = L_SCLERA
    label[ri[iris]] = L_IRIS
    iris_r[ri] = ek["d"] / ek["R"]
    iris_a[ri] = ek["ang"]
    w_wet[ri] = np.maximum(w_wet[ri], ek["wet"])
    # lashes: dark texels within 3 mm of the eye white, outside the iris (not the lid crease above)
    d_white = cKDTree(pos[ri[ek["white"]]]).query(pos[ri])[0]
    w_lash[ri] = np.maximum(w_lash[ri], np.where(~ek["white"] & (ek["d"] > ek["R"] * 1.15) & (d_white < 0.0135),
                                                 sstep(0.14, 0.08, Lb[ri]), 0.0))
    # brows: the brow window above the eye (above the lid crease), texels darker than the skin around them (same hue, ~0.75x)
    cx, cy, cz = ek["centre"]
    win = np.flatnonzero(skin & ~hair_s & (np.abs(pos[:, 0] - cx) < 0.12) & (pos[:, 2] > cz + 0.065)
                         & (pos[:, 2] < cz + 0.13) & (pos[:, 1] < cy + 0.02))
    sub = win[::7]
    nb = cKDTree(pos[sub]).query(pos[win], k=200)[1]
    medL = np.median(Lb[sub][nb], axis=1)
    w_brow[win] = np.maximum(w_brow[win], sstep(0.95, 0.80, Lb[win] / medL))
# lips: bluer than the skin around them (b/r ~0.57 against ~0.50) inside the mouth window
mouth_win = skin & ~hair_s & (np.abs(pos[:, 0] - X_MID) < HALF_W * 1.2) & (np.abs(pos[:, 2] - MOUTH_CZ) < 0.06) \
    & (pos[:, 1] < -0.30)
w_lip = np.where(mouth_win, sstep(0.53, 0.57, base[:, 2] / (base[:, 0] + 0.02)), 0.0)
# hair share: 1 on hair; on skin near the hair, darkening toward hair from the local skin level
w_hair = hair_s.astype(np.float64)
near = np.flatnonzero(skin & ~hair_s & (label == L_SKIN))
dh_all, _ = cKDTree(pos[np.flatnonzero(hair_s)[::3]]).query(pos[near], k=1, distance_upper_bound=0.027)
near = near[np.isfinite(dh_all)]
sk_pool = np.flatnonzero(skin & ~hair_s)[::11]
nb = cKDTree(pos[sk_pool]).query(pos[near], k=64)[1]
Lref = np.percentile(Lb[sk_pool][nb], 75, axis=1)
L_HAIR = float(np.median(Lb[hair_s]))
w_hair[near] = np.clip((Lref - Lb[near]) / np.maximum(Lref - L_HAIR, 1e-3), 0, 1) ** 1.5
w_hair[(w_brow > 0) | (w_lash > 0) | (w_lip > 0) | (w_wet > 0)] *= 0.0
style_fields = dict(hair=w_hair, brow=w_brow, lash=w_lash, lip=w_lip, wet=w_wet, nostril=wn,
                    iris_r=iris_r, iris_a=iris_a)
log(f"style regions: hair {int((w_hair > 0.5).sum())}, brow {int((w_brow > 0.5).sum())}, lash {int((w_lash > 0.5).sum())}, "
    f"lip {int((w_lip > 0.5).sum())}, iris {int((label == L_IRIS).sum())}, sclera {int((label == L_SCLERA).sum())} texels")


nts[:, 2] = np.maximum(nts[:, 2], 0.05)
nts /= np.linalg.norm(nts, axis=1, keepdims=True)
maps = {
    "base_color": to_image(np.clip(base, 0, 1), 0.0),
    "metallic_roughness": to_image(np.stack([ao, np.clip(rough, 0.04, 1), metal], 1), 0.0),
    "normal": to_image(nts * 0.5 + 0.5, 0.5),
    "emissive": to_image(np.clip(emis, 0, 1), 0.0),
}
os.makedirs(os.path.join(rig_dir, "textures"), exist_ok=True)
png = {}
for name, img in maps.items():
    path = os.path.join(rig_dir, "textures", name + ".png")
    if name == "normal":
        q = np.round(np.clip(img, 0, 1) * 65535).astype(np.uint16)
        # 16-bit RGB PNG (Pillow writes 16-bit only for single channel; use pypng-free manual path)
        import zlib
        raw = b"".join(b"\0" + q[r].astype(">u2").tobytes() for r in range(N))
        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        blob = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 16, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
        open(path, "wb").write(blob)
    else:
        Image.fromarray(np.round(np.clip(img, 0, 1) * 255).astype(np.uint8), "RGB").save(path, optimize=False, compress_level=6)
    png[name] = open(path, "rb").read()
    log(f"wrote {name}.png ({len(png[name]) / 1e6:.1f} MB)")

glb_path = os.path.join(rig_dir, "avatar_core.glb")
gltf, binc = read_glb(glb_path)
names = {im["name"] for im in gltf["images"]}
assert names == set(png), f"GLB images {names} != {set(png)}"
for im in gltf["images"]:
    im["mimeType"] = "image/png"
write_glb(glb_path, gltf, binc, png)
log(f"patched {glb_path} ({os.path.getsize(glb_path) / 1e6:.1f} MB)")

lab_img = np.zeros((N, N), np.uint8)
lab_img[ys_, xs_] = label
np.savez_compressed(os.path.join(rig_dir, "style_regions.npz"), label=lab_img[ny, nx],
                    **{k: to_image(v[:, None], 0.0)[..., 0].astype(np.float16) for k, v in style_fields.items()})
log("wrote style_regions.npz")
