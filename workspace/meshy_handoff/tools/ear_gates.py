"""Pass/fail gates for the ear-root texture fix (both ears) of the human head.

    python ear_gates.py <new.glb> <reference.glb> <bake_data.npz> <out_dir>

E1  chips and sawtooth, measured on the rendered views (side and rear three-quarter, each ear, 0.058 mm per
    pixel), at least 1 mm inside ROOT_BAND of the ear: skin protrusions and hair specks narrower than 1.5 mm (pixels a
    binary opening with a 0.75 mm disk removes), not within 1.5 mm of an occlusion edge (a depth step over
    1 mm: the ear in front of the scalp, where thin hair slivers are hidden surface, not texture).
    Gate: at most E1_MAX_FRAC of the reference build's count.
    (The first version counted scalp texels by a 6 mm hair vote and missed the chips on the helix back
    slope, where the slope's own skin dilutes the vote; this measure does not share the build's logic.)
E2  no hair-coloured texels on the ear core (ear_segment, protrusion line ROOT_MM): the dark marks
E3  every covered texel farther than ZONE_R from both ear centres is byte-identical to the reference, in all
    four maps (gutter texels are reported, not gated). The zone is grown by 1 texel in the atlas because this
    checker rasterises with PIL and the build with its own conservative rasteriser: at island edges the two
    can give one texel different triangles (seen: 2 texels at 0.2016 / 0.2256 on a seam).
E4  the mesh is byte-identical: every GLB buffer view that is not an image, and the JSON outside the images
Also writes side and rear three-quarter views of both ears (unlit texture, CPU) before / after to out_dir.

The skull is fitted per ear independently of the build: a quadric height field x = f(y, z) (Blender
coordinates) through the head-side vertices within FIT_R of the ear centre, refitted 6 times without the
vertices standing out more than 1 mm (the ear). Protrusion = outward distance above that surface.
"""
import io
import json
import os
import struct
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

MM = 0.0045                  # model units per millimetre (teeth: 10 mm = 0.045, BUILD-NOTES)
ZONE_R = 0.20                # ear processing zone radius around each ear centre (must match the build)
FIT_R = 0.26                 # skull fit radius around the ear centre
CORE_MM = 6.0                # ear core: more than this above the skull, connected to the ear rim
GROW_MM = 2.0                # the ear grows from its core through vertices more than this out ...
GROW_R = 2.5 * 0.0045        # ... and within 2.5 mm of the core (5 mm walked into a hair lock on the left helix)
ROOT_MM = 2.0                # ear / scalp line on the ear's triangles
BLEND_MM = 1.0               # width of the hair <-> skin blend across that line
N = 4096


def read_glb(path):
    data = open(path, "rb").read()
    jl = struct.unpack_from("<I", data, 12)[0]
    g = json.loads(data[20:20 + jl])
    return g, data[20 + jl + 8:]


def accessor(g, b, i):
    a = g["accessors"][i]
    v = g["bufferViews"][a["bufferView"]]
    n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
    dt = {5126: np.float32, 5125: np.uint32, 5123: np.uint16}[a["componentType"]]
    off = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    r = np.frombuffer(b, dt, a["count"] * n, off)
    return r.reshape(-1, n) if n > 1 else r


def images(g, b):
    mat = g["materials"][0]
    pbr = mat["pbrMetallicRoughness"]
    out = {}
    for name, ref in (("base", pbr.get("baseColorTexture")), ("mr", pbr.get("metallicRoughnessTexture")),
                      ("normal", mat.get("normalTexture")), ("emissive", mat.get("emissiveTexture"))):
        if ref is None:
            continue
        v = g["bufferViews"][g["images"][g["textures"][ref["index"]]["source"]]["bufferView"]]
        o = v.get("byteOffset", 0)
        out[name] = np.asarray(Image.open(io.BytesIO(b[o:o + v["byteLength"]])))
    return out


def is_hair_col(c):
    return (c.max(1) < 0.16) | ((c[:, 2] > c[:, 0] + 0.08) & (c.max(1) < 0.55))


def mesh(g, b):
    pr = g["meshes"][0]["primitives"][0]
    gp = accessor(g, b, pr["attributes"]["POSITION"]).astype(np.float64)
    P = np.stack([gp[:, 0], -gp[:, 2], gp[:, 1]], 1)                      # glTF -> Blender
    UV = accessor(g, b, pr["attributes"]["TEXCOORD_0"]).astype(np.float64)  # glTF: v down = image rows
    I = accessor(g, b, pr["indices"]).astype(np.int64).reshape(-1, 3)
    return P, UV, I


def raster_ids(UV, I):
    """Triangle id per atlas texel (-1 empty), drawn as polygons with the id in RGB."""
    im = Image.new("RGB", (N, N), (0, 0, 0))
    d = ImageDraw.Draw(im)
    px = UV * N
    for t, tri in enumerate(I):
        k = t + 1
        d.polygon([tuple(px[v]) for v in tri], fill=(k & 255, (k >> 8) & 255, (k >> 16) & 255))
    a = np.asarray(im).astype(np.int64)
    return a[..., 0] + (a[..., 1] << 8) + (a[..., 2] << 16) - 1


def bary(px, tri_px):
    a, b, c = tri_px[:, 0], tri_px[:, 1], tri_px[:, 2]
    v0, v1, v2 = b - a, c - a, px - a
    d00, d01, d11 = (v0 * v0).sum(1), (v0 * v1).sum(1), (v1 * v1).sum(1)
    d20, d21 = (v2 * v0).sum(1), (v2 * v1).sum(1)
    den = d00 * d11 - d01 * d01
    den = np.where(np.abs(den) < 1e-20, 1e-20, den)
    w1 = (d11 * d20 - d01 * d21) / den
    w2 = (d00 * d21 - d01 * d20) / den
    return np.clip(np.stack([1 - w1 - w2, w1, w2], 1), 0, 1)


def ear_centres(P, I, bake):
    PC = bake["pos"][bake["tri_vert"]].astype(np.float64)
    d, tm = cKDTree(PC.mean(1)).query(P[I].mean(1))
    assert d.max() < 1e-5, "GLB and bake data differ"
    out = {}
    for side, sgn in (("right", -1.0), ("left", 1.0)):
        out[side] = (ear_centre(P, I, bake[f"ear_{side}"][tm], sgn), sgn)
    return out


def ear_centre(P, I, tri_mask, sgn):
    """Centre of the build's ear triangle set, moved out to its outermost x (the ear rim)."""
    v = P[np.unique(I[tri_mask])]
    c = v.mean(0)
    c[0] = v[:, 0].min() if sgn < 0 else v[:, 0].max()
    return c


def protrusion(P, centre, sgn):
    """Per-vertex outward height above a robust quadric fit of the head side near the ear."""
    near = np.linalg.norm(P - centre, axis=1) < FIT_R
    idx = np.flatnonzero(near & (sgn * P[:, 0] > 0.10))
    y, z, x = P[idx, 1], P[idx, 2], P[idx, 0]
    A = np.stack([np.ones_like(y), y, z, y * y, y * z, z * z], 1)
    keep = np.ones(len(idx), bool)
    for _ in range(6):
        coef, *_ = np.linalg.lstsq(A[keep], x[keep], rcond=None)
        h = sgn * (x - A @ coef)
        keep = h < 1.0 * MM
    y, z = P[:, 1], P[:, 2]
    f = np.stack([np.ones_like(y), y, z, y * y, y * z, z * z], 1) @ coef
    return sgn * (P[:, 0] - f), near


def ear_segment(P, I, centre, sgn):
    """The ear as geometry: per-vertex protrusion h and a mask of the ear's vertices.

    Hair volume also stands out several mm, so height alone is not enough. The ear core is the connected
    region (welded mesh edges) more than CORE_MM out that holds the most protruding vertex near the centre;
    the ear is the core grown through vertices more than GROW_MM out and within GROW_R of the core, so it
    reaches down to its root without walking into the hair locks around it."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    h, near = protrusion(P, centre, sgn)
    upos, wid = np.unique(np.round(P, 6), axis=0, return_inverse=True)
    wid = wid.ravel()
    nw = len(upos)
    hw = np.full(nw, -np.inf)
    np.maximum.at(hw, wid, h)
    nearw = np.zeros(nw, bool)
    nearw[wid[near]] = True
    E = wid[np.concatenate([I[:, [0, 1]], I[:, [1, 2]], I[:, [2, 0]]])]

    def component(mask, seed):
        e = E[mask[E[:, 0]] & mask[E[:, 1]]]
        A = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(nw, nw))
        _, lab = connected_components(A, directed=False)
        return mask & (lab == lab[seed])

    seed = np.flatnonzero(nearw)[np.argmax(hw[nearw])]
    core = component(nearw & (hw > CORE_MM * MM), seed)
    dcore = cKDTree(upos[core]).query(upos)[0]
    ear_w = component(nearw & (((hw > GROW_MM * MM) & (dcore < GROW_R)) | core), seed)
    return h, ear_w[wid]


def texel_classes(P, I, t, w, pos, centre, sgn):
    """Per texel: zone (inside the ear's processing zone), ear weight 0..1 (1 = ear, 0 = scalp; ramps over
    BLEND_MM across the ROOT_MM protrusion line, only on triangles that touch the ear), protrusion."""
    h, ear_v = ear_segment(P, I, centre, sgn)
    zone = (np.linalg.norm(pos - centre, axis=1) < ZONE_R) & (sgn * pos[:, 0] > 0.10)
    ht = np.einsum("nk,nk->n", w, h[I[t]])
    touch = ear_v[I[t]].any(1)
    lo, hi = (ROOT_MM - BLEND_MM / 2) * MM, (ROOT_MM + BLEND_MM / 2) * MM
    ramp = np.clip((ht - lo) / (hi - lo), 0.0, 1.0)
    ear_w = np.where(zone & touch, ramp, 0.0)
    return zone, ear_w, ht


def texels(path, bake):
    g, b = read_glb(path)
    P, UV, I = mesh(g, b)
    tid = raster_ids(UV, I)
    ys, xs = np.nonzero(tid >= 0)
    t = tid[ys, xs]
    w = bary(np.stack([xs + 0.5, ys + 0.5], 1), UV[I[t]] * N)
    pos = np.einsum("nk,nkd->nd", w, P[I[t]])
    return dict(g=g, b=b, P=P, UV=UV, I=I, tid=tid, ys=ys, xs=xs, t=t, w=w, pos=pos, img=images(g, b))


def ear_metrics(T, ears):
    base = T["img"]["base"][T["ys"], T["xs"], :3].astype(np.float64) / 255
    hair = is_hair_col(base)
    res = {}
    for side, (c, sgn) in ears.items():
        zone, ear_w, _ = texel_classes(T["P"], T["I"], T["t"], T["w"], T["pos"], c, sgn)
        scalp = zone & (ear_w == 0.0)          # gated outside the blend band only
        ear = zone & (ear_w == 1.0)
        si = np.flatnonzero(scalp)
        pool = si[::3]
        tree = cKDTree(T["pos"][pool])
        cnt = tree.query_ball_point(T["pos"][si], 6 * MM, return_length=True)
        nb = tree.query_ball_point(T["pos"][si], 6 * MM)
        fr = np.array([hair[pool[j]].mean() if len(j) else 0.0 for j in nb])
        chips = si[(~hair[si]) & (fr > 0.75) & (cnt >= 8)]
        marks = np.flatnonzero(ear & hair)
        res[side] = dict(chips=len(chips), marks=len(marks), scalp=int(scalp.sum()), ear=int(ear.sum()),
                         zone_tex=int(zone.sum()), chip_idx=chips, mark_idx=marks)
    return res


ROOT_BAND = 20 * 0.0045       # ear-root band processed by the build and measured by E1 (12 mm missed
                              # the notches on the hairline behind the lower right ear)
E1_MAX_FRAC = 0.10


def image_chips(T, ears, out_dir=None, tag=""):
    """E1 count per ear: thin skin protrusions + thin hair specks in the rendered views, in the root band."""
    from scipy import ndimage
    r = int(round(0.75 / (2 * 0.13 / MM / 1000)))                   # 0.75 mm in pixels at R=1000, half=0.13
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    disk = (xx * xx + yy * yy) <= r * r
    res = {}
    for side, (c, sgn) in ears.items():
        _, ear_v = ear_segment(T["P"], T["I"], c, sgn)
        dv = cKDTree(T["P"][ear_v]).query(T["P"])[0]
        vband = np.repeat((dv < ROOT_BAND).astype(float)[:, None] * 255, 3, 1)
        total = 0
        for yaw in (0, 45):
            img, zb = view(T, c, sgn, yaw, R=1000, half=0.13, return_depth=True)
            col = np.asarray(img, np.float64) / 255
            # occlusion edges (the ear in front of the scalp, the head silhouette): a depth step over 1 mm
            # between neighbouring pixels; thin regions there are hidden surface, not texture
            zf = np.where(np.isfinite(zb), zb, 1e3)
            step = np.zeros(zb.shape, bool)
            step[:, 1:] |= np.abs(np.diff(zf, axis=1)) > MM
            step[1:, :] |= np.abs(np.diff(zf, axis=0)) > MM
            near_edge = ndimage.binary_dilation(step, iterations=2 * r)
            band = np.asarray(view(T, c, sgn, yaw, R=1000, half=0.13, vcol=vband), np.float64)[..., 0] > 127
            band = ndimage.binary_erosion(band, iterations=int(round(1.0 / (2 * 0.13 / MM / 1000))))  # 1 mm in
            covered = (col != 14 / 255).any(2)
            hair = is_hair_col(col.reshape(-1, 3)).reshape(col.shape[:2]) & covered
            skin = covered & ~hair
            thin_skin = skin & ~ndimage.binary_opening(skin, disk)
            thin_hair = hair & ~ndimage.binary_opening(hair, disk)
            bad = (thin_skin | thin_hair) & band & ~near_edge
            total += int(bad.sum())
            if out_dir:
                ov = (col * 255).astype(np.float64)
                ov[~band] *= 0.45
                ov[bad] = [255, 0, 255]
                Image.fromarray(ov.astype(np.uint8)).save(os.path.join(out_dir, f"e1_{tag}{side}_{yaw}.png"))
        res[side] = total
    return res


def view(T, centre, sgn, yaw_deg, R=700, half=0.20, vcol=None, return_depth=False):
    """Orthographic unlit view of one ear: camera outside the ear's side, rotated yaw_deg toward the back."""
    P, UV, I = T["P"], T["UV"], T["I"]
    a = np.radians(yaw_deg)
    out = np.array([sgn, 0.0, 0.0])
    back = np.array([0.0, 1.0, 0.0])                    # Blender +y = back of the head
    d = np.cos(a) * out + np.sin(a) * back                  # direction from the ear to the camera
    up = np.array([0.0, 0.0, 1.0])
    right = np.cross(up, d)
    right /= np.linalg.norm(right)
    rel = P - centre
    sx = (rel @ right / half * 0.5 + 0.5) * R
    sy = (0.5 - rel @ up / half * 0.5) * R
    depth = -(rel @ d)
    tri = I[(np.linalg.norm(P[I].mean(1) - centre, axis=1) < half * 1.6)]
    base = T["img"]["base"][..., :3].astype(np.float32)
    zb = np.full((R, R), np.inf)
    col = np.full((R, R, 3), 14.0, np.float32)
    for f in tri:
        x, y, z = sx[f], sy[f], depth[f]
        x0, x1 = max(0, int(x.min())), min(R - 1, int(np.ceil(x.max())))
        y0, y1 = max(0, int(y.min())), min(R - 1, int(np.ceil(y.max())))
        if x1 < x0 or y1 < y0:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        den = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
        if abs(den) < 1e-12:
            continue
        l0 = ((y[1] - y[2]) * (gx - x[2]) + (x[2] - x[1]) * (gy - y[2])) / den
        l1 = ((y[2] - y[0]) * (gx - x[2]) + (x[0] - x[2]) * (gy - y[2])) / den
        l2 = 1 - l0 - l1
        m = (l0 >= 0) & (l1 >= 0) & (l2 >= 0)
        dd = l0 * z[0] + l1 * z[1] + l2 * z[2]
        sub = zb[y0:y1 + 1, x0:x1 + 1]
        m &= dd < sub
        if not m.any():
            continue
        sub[m] = dd[m]
        if vcol is not None:                                # debug: per-vertex colours instead of the texture
            col[y0:y1 + 1, x0:x1 + 1][m] = (l0[..., None] * vcol[f[0]] + l1[..., None] * vcol[f[1]]
                                            + l2[..., None] * vcol[f[2]])[m]
            continue
        uv = l0[..., None] * UV[f[0]] + l1[..., None] * UV[f[1]] + l2[..., None] * UV[f[2]]
        px = np.clip((uv[..., 0] * N).astype(int), 0, N - 1)
        py = np.clip((uv[..., 1] * N).astype(int), 0, N - 1)
        col[y0:y1 + 1, x0:x1 + 1][m] = base[py[m], px[m]]
    img = Image.fromarray(col.clip(0, 255).astype(np.uint8))
    return (img, zb) if return_depth else img


def main():
    new_p, ref_p, bake_p, out_dir = sys.argv[1:5]
    os.makedirs(out_dir, exist_ok=True)
    bake = np.load(bake_p)
    new, ref = texels(new_p, bake), texels(ref_p, bake)
    ears = ear_centres(new["P"], new["I"], bake)
    ok = True

    m_new, m_ref = ear_metrics(new, ears), ear_metrics(ref, ears)
    c_new, c_ref = image_chips(new, ears, out_dir, "new_"), image_chips(ref, ears, out_dir, "ref_")
    for side in ears:
        a, r = m_new[side], m_ref[side]
        e1 = c_new[side] <= E1_MAX_FRAC * c_ref[side]
        e2 = a["marks"] == 0
        ok &= e1 and e2
        print(f"{side} ear: zone {a['zone_tex']} texels (ear core {a['ear']})")
        print(f"  E1 thin chips/specks in the views: {c_new[side]} px (reference {c_ref[side]}, "
              f"{100 * c_new[side] / max(c_ref[side], 1):.1f} %; gate <= {100 * E1_MAX_FRAC:.0f} %)  {'PASS' if e1 else 'FAIL'}")
        print(f"  E2 hair marks on the ear core: {a['marks']} (reference {r['marks']})  {'PASS' if e2 else 'FAIL'}")

    # E3: covered texels outside both zones identical in every map
    outside = np.ones(len(new["t"]), bool)
    for c, sgn in ears.values():
        outside &= ~((np.linalg.norm(new["pos"] - c, axis=1) < ZONE_R) & (sgn * new["pos"][:, 0] > 0.10))
    from scipy import ndimage
    zimg = np.zeros((N, N), bool)
    zimg[new["ys"][~outside], new["xs"][~outside]] = True
    outside &= ~ndimage.binary_dilation(zimg, structure=np.ones((3, 3)))[new["ys"], new["xs"]]
    assert np.array_equal(new["tid"], ref["tid"]), "atlas layout differs"
    covered = new["tid"] >= 0
    for name in new["img"]:
        A, B = new["img"][name], ref["img"][name]
        same = A.shape == B.shape and A.dtype == B.dtype
        if not same:
            print(f"  E3 {name}: shape/dtype differ {A.shape} {A.dtype} vs {B.shape} {B.dtype}  FAIL")
            ok = False
            continue
        diff = (A != B).reshape(N, N, -1).any(2)
        bad = diff[new["ys"][outside], new["xs"][outside]].sum()
        in_zone = diff[new["ys"][~outside], new["xs"][~outside]].sum()
        gut = (diff & ~covered).sum()
        ok &= bad == 0
        print(f"  E3 {name}: outside-zone texels changed {bad} {'PASS' if bad == 0 else 'FAIL'}; "
              f"in-zone changed {in_zone}; gutter changed {gut}")

    # E4: mesh bytes
    img_views = {im["bufferView"] for im in new["g"]["images"]}
    bad_views = []
    for i, (va, vb) in enumerate(zip(new["g"]["bufferViews"], ref["g"]["bufferViews"])):
        if i in img_views:
            continue
        oa, ob = va.get("byteOffset", 0), vb.get("byteOffset", 0)
        if new["b"][oa:oa + va["byteLength"]] != ref["b"][ob:ob + vb["byteLength"]]:
            bad_views.append(i)
    strip = lambda g: {k: v for k, v in g.items() if k not in ("bufferViews", "buffers", "images")}
    e4 = not bad_views and strip(new["g"]) == strip(ref["g"])
    ok &= e4
    print(f"  E4 mesh/rig/morph bytes identical: {'PASS' if e4 else 'FAIL ' + str(bad_views)}")

    # views: side and rear three-quarter, both ears, reference (top) vs new (bottom)
    tiles = []
    for T in (ref, new):
        row = [view(T, c, sgn, yaw) for side, (c, sgn) in ears.items() for yaw in (0, 45)]
        tiles.append(row)
    W = 350
    sheet = Image.new("RGB", (4 * W + 30, 2 * W + 10), (60, 60, 60))
    for r, row in enumerate(tiles):
        for k, im in enumerate(row):
            sheet.paste(im.resize((W, W)), (k * (W + 10), r * (W + 10)))
    sheet.save(os.path.join(out_dir, "ear_views.png"))
    for k, (side, (c, sgn)) in enumerate(ears.items()):
        for yaw in (0, 45):
            view(new, c, sgn, yaw, R=1000).save(os.path.join(out_dir, f"{side}_{yaw}_new.png"))
            view(ref, c, sgn, yaw, R=1000).save(os.path.join(out_dir, f"{side}_{yaw}_ref.png"))
    print("RESULT:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
