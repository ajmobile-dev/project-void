"""In-memory texture fixes for the face (the GLB is never changed).

lid_band(): the onyx head has a light grey, fibrous band painted on each lower lid, which reads as eyeball
when the eye is shut. It is repainted with the local dark lid colour, keeping the fine detail, and the
metallic-roughness texels under it take the surrounding skin's values. A thin rim at the opening is kept.

Texels are tied to the surface by rasterising the lid triangles in UV space, so every texel knows its
3D position: the band is "light texels on the lower lid that are off the eyeball sphere".
"""
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

RIM = 0.0010            # texels closer than this to the eyeball sphere are the rim: kept
RIM_SOFT = 0.0010       # blend width past the rim
LIGHT_LO, LIGHT_HI = 5.0, 30.0     # luminance over the local dark colour where the repaint starts / is full
GUTTER = 4              # texels of island padding that follow their island


def raster(P, UV, tris, W, H):
    """Texels covered by triangles (texel centres) -> (tx, ty, xyz)."""
    uv = UV[tris] * [W, H] - 0.5                     # texel-centre coordinates
    lo = np.floor(uv.min(1)).astype(int)
    span = np.ceil(uv.max(1)).astype(int) - lo + 1
    out_t, out_p = [], []
    for K in np.unique(np.clip(span.max(1), 1, 64)):
        sel = np.clip(span.max(1), 1, 64) == K
        if K == 64:
            sel &= span.max(1) <= 256
            K = int(span[sel].max()) if sel.any() else 0
        if not sel.any():
            continue
        oy, ox = np.mgrid[0:K, 0:K]
        off = np.c_[ox.ravel(), oy.ravel()]
        for c0 in range(0, sel.sum(), max(1, 400000 // (K * K))):
            ii = np.nonzero(sel)[0][c0:c0 + max(1, 400000 // (K * K))]
            q = lo[ii][:, None, :] + off[None]                       # n, K*K, 2
            a, b, c = uv[ii, 0][:, None], uv[ii, 1][:, None], uv[ii, 2][:, None]
            v0, v1, v2 = b - a, c - a, q - a
            den = v0[..., 0] * v1[..., 1] - v1[..., 0] * v0[..., 1]
            den = np.where(np.abs(den) < 1e-12, 1e-12, den)
            l1 = (v2[..., 0] * v1[..., 1] - v1[..., 0] * v2[..., 1]) / den
            l2 = (v0[..., 0] * v2[..., 1] - v2[..., 0] * v0[..., 1]) / den
            l0 = 1 - l1 - l2
            e = -1e-3
            ins = (l0 >= e) & (l1 >= e) & (l2 >= e)
            n_, k_ = np.nonzero(ins)
            T = tris[ii[n_]]
            p = (P[T[:, 0]] * l0[n_, k_, None] + P[T[:, 1]] * l1[n_, k_, None] + P[T[:, 2]] * l2[n_, k_, None])
            out_t.append(q[n_, k_])
            out_p.append(p)
    t = np.concatenate(out_t)
    p = np.concatenate(out_p)
    ok = (t[:, 0] >= 0) & (t[:, 0] < W) & (t[:, 1] >= 0) & (t[:, 1] < H)
    t, p = t[ok], p[ok]
    key = t[:, 1] * W + t[:, 0]
    key, first = np.unique(key, return_index=True)
    return t[first, 0], t[first, 1], p[first]


def _lum(rgb):
    return rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114


NORMAL_FLATTEN = 0.85   # share of the band's fibrous normal-map relief that is smoothed away


def lid_band(P, UV, idx, eyes, base, mr, normal=None):
    """base: H x W x 4 uint8 (sRGB), mr: h x w x 4 uint8, normal: optional H x W x 4 uint8.
    Returns (new_base, new_mr, new_normal or None, info); inputs untouched."""
    H, W = base.shape[:2]
    h, w = mr.shape[:2]
    out_b, out_m = base.copy(), mr.copy()
    c = P[idx].mean(1)
    alpha_b = np.zeros((H, W), np.float32)
    target_b = np.zeros((H, W, 3), np.float32)
    covered = np.zeros((H, W), bool)
    target_m = np.zeros((H, W, 3), np.float32)
    info = {}
    for tag, e in eyes.items():
        cx, cy, cz = e["centre"]
        R = e["radius"]
        lx, yb = np.array(e["lid_x"]), np.array(e["lid_bottom"])
        sel = (np.abs(c[:, 0] - cx) < 0.15) & (c[:, 1] > cy - 0.11) & (c[:, 1] < cy + 0.02) & (c[:, 2] > cz - 0.03)
        tx, ty, p = raster(P, UV, idx[sel], W, H)
        covered[ty, tx] = True
        r = np.linalg.norm(p - e["centre"], axis=1) - R
        col = base[ty, tx, :3].astype(np.float32)
        L = _lum(col)
        # lower lid: under the opening's lower line (inside its x span) or below the eye centre
        ylid = np.interp(p[:, 0], lx, yb)
        inspan = (p[:, 0] > lx.min()) & (p[:, 0] < lx.max())
        inner = np.sign(cx) * (p[:, 0] - cx) < 0                # toward the nose (the band's tail)
        lower = np.where(inspan, p[:, 1] < ylid + 0.004, inner & (p[:, 1] < cy)) & (p[:, 1] < cy + 0.01)
        skin = r > RIM
        dark = skin & (L < np.percentile(L[skin], 60))
        tree = cKDTree(p[dark])
        _, nn = tree.query(p, k=24)
        dcol = col[dark][nn].mean(1)                           # local dark lid colour
        Ld = _lum(dcol)
        # detail: luminance over its local mean along the band (texture space)
        img_L = np.zeros((H, W), np.float32)
        img_m = np.zeros((H, W), np.float32)
        cand = lower & skin & (L > Ld + LIGHT_LO)
        img_L[ty[cand], tx[cand]] = L[cand]
        img_m[ty[cand], tx[cand]] = 1
        y0, y1, x0, x1 = ty[cand].min() - 8, ty[cand].max() + 9, tx[cand].min() - 8, tx[cand].max() + 9
        y0, x0 = max(y0, 0), max(x0, 0)
        sL = ndimage.gaussian_filter(img_L[y0:y1, x0:x1], 3.0)
        sm = ndimage.gaussian_filter(img_m[y0:y1, x0:x1], 3.0)
        mean_L = (sL / np.maximum(sm, 1e-6))[np.clip(ty - y0, 0, sL.shape[0] - 1), np.clip(tx - x0, 0, sL.shape[1] - 1)]
        ratio = np.clip(L / np.maximum(mean_L, 1.0), 0.6, 1.5)
        a = np.clip((L - Ld - LIGHT_LO) / (LIGHT_HI - LIGHT_LO), 0, 1)
        a = a * a * (3 - 2 * a)
        a *= np.clip((r - RIM) / RIM_SOFT, 0, 1) * lower
        target = dcol * ratio[:, None]
        m = a > 0
        alpha_b[ty[m], tx[m]] = np.maximum(alpha_b[ty[m], tx[m]], a[m])
        target_b[ty[m], tx[m]] = target[m]
        # metallic-roughness: the band takes the local skin values
        mcol = mr[ty * h // H, tx * w // W, :3].astype(np.float64)
        mdark = mcol[dark][nn].mean(1)
        target_m[ty[m], tx[m]] = mdark[m]
        info[tag] = dict(texels=int(m.sum()), full=int((a > 0.99).sum()), dark_L=float(np.median(Ld[m])) if m.any() else 0)
    # island padding (gutter) next to repainted texels follows them, so mips do not bleed the old band
    if GUTTER:
        _, (iy, ix) = ndimage.distance_transform_edt(~covered, return_indices=True)
        d = ndimage.distance_transform_edt(~covered)
        g = (~covered) & (d <= GUTTER) & (alpha_b[iy, ix] > 0)
        alpha_b[g] = alpha_b[iy[g], ix[g]]
        target_b[g] = target_b[iy[g], ix[g]]
        target_m[g] = target_m[iy[g], ix[g]]
    m = alpha_b > 0
    a = alpha_b[m][:, None]
    out_b[m, :3] = np.clip(base[m, :3] * (1 - a) + target_b[m] * a, 0, 255).round().astype(np.uint8)
    # metallic-roughness map (lower resolution): block means of the alpha and of alpha * target
    f = H // h
    aw = alpha_b.reshape(h, f, w, f).mean((1, 3))
    tw = (target_m * alpha_b[..., None]).reshape(h, f, w, f, 3).sum((1, 3)) / np.maximum(
        alpha_b.reshape(h, f, w, f).sum((1, 3)), 1e-6)[..., None]
    mm = aw > 0
    out_m[mm, :3] = np.clip(mr[mm, :3] * (1 - aw[mm, None]) + tw[mm] * aw[mm, None], 0, 255).round().astype(np.uint8)
    out_n = None
    if normal is not None and normal.shape[:2] == (H, W):
        # the band's fibres are also in the normal map: blend toward a blurred normal (within the covered
        # surface only, so island padding does not leak in)
        out_n = normal.copy()
        ys, xs = np.nonzero(m)
        y0, y1, x0, x1 = max(ys.min() - 16, 0), ys.max() + 17, max(xs.min() - 16, 0), xs.max() + 17
        cov = (covered | (alpha_b > 0))[y0:y1, x0:x1].astype(np.float32)
        wsum = ndimage.gaussian_filter(cov, 4.0)
        an = alpha_b[y0:y1, x0:x1] * NORMAL_FLATTEN
        sub = normal[y0:y1, x0:x1, :3].astype(np.float32)
        for k in range(3):
            bl = ndimage.gaussian_filter(sub[..., k] * cov, 4.0) / np.maximum(wsum, 1e-6)
            sub[..., k] = sub[..., k] * (1 - an) + bl * an
        out_n[y0:y1, x0:x1, :3] = np.clip(sub, 0, 255).round().astype(np.uint8)
    info["base_texels"] = int(m.sum())
    info["mr_texels"] = int(mm.sum())
    return out_b, out_m, out_n, info
