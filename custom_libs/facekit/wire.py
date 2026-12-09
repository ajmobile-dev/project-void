"""Wireframe data for a head: which triangles the wireframe draws and what each vertex is (eyeball, brow).

The textured head is never changed. A dense mesh (the onyx head has 1.6M triangles) is simplified for the
wireframe only, and every simplified point is snapped to the nearest real vertex, so the wireframe is a set
of triangles over the head's own vertices: it follows every morph, joint and gaze for free.

Regions, per vertex (bit flags): 1 eyeball (raw heads: the gaze-jointed eyeballs; never wired), 2 brow
(white): the patch above each eye whose paint stands out from the skin around it; none when nothing does.

Eyes (eye_shapes): each eye opening is an exact shape fitted to the head's blink motion, drawn per pixel by
the shader: black socket, white cornea, no wires, smooth edges at any mesh density. The opening lies between
the upper lid margin (the vertices the blink moves down the most) and the lower lid margin (moved up the
most); each margin is a polynomial y(s) across the eye, s = -1 .. 1 corner to corner. The blink is linear
in its morph weights, so the margins at any blink are the same polynomials plus weight x the fitted motion.
"""
import hashlib
import os
import time

import numpy as np
from scipy.spatial import cKDTree

WIRE_TRIS = 56_000            # meshes above this many triangles are simplified for the wireframe (~avatar_core)
EYEBALL, BROW, BROW_ZONE = 1, 2, 4    # BROW_ZONE: where the shader draws the painted brow
CORNEA = 0.45                 # cornea radius / the opening's height at its middle
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "facekit")


def _log(msg):
    print(f"[meshy] {msg}", flush=True)


def wire_tris(P, idx, budget=WIRE_TRIS, key=None):
    """Triangles (N, 3) over the head's own vertex ids for the wireframe. Simplified when over budget."""
    idx = idx[(idx[:, 0] != idx[:, 1]) & (idx[:, 1] != idx[:, 2]) & (idx[:, 0] != idx[:, 2])]
    if len(idx) <= budget:
        return idx.astype(np.uint32)
    path = None
    if key:
        os.makedirs(CACHE, exist_ok=True)
        h = hashlib.sha1(key.encode() + idx[:: max(1, len(idx) // 4096)].tobytes()).hexdigest()[:16]
        path = os.path.join(CACHE, f"wire3-{h}-{budget}.npy")
        if os.path.isfile(path):
            return np.load(path)
    import fast_simplification
    from fast_simplification import replay_simplification
    t0 = time.monotonic()
    # weld the copies a UV seam makes (same position), so only real holes are open edges
    used = np.unique(idx)                                 # simplify only the vertices the triangles use
    _, first_of, weld = np.unique(np.round(P[used] * 1e6).astype(np.int64), axis=0,
                                  return_index=True, return_inverse=True)
    remap = np.full(len(P), -1, np.int64)
    remap[used] = weld.ravel()
    used = used[first_of]                                 # one real vertex per welded point
    pu, tu = P[used].astype(np.float32), remap[idx].astype(np.int64)
    tu = tu[(tu[:, 0] != tu[:, 1]) & (tu[:, 1] != tu[:, 2]) & (tu[:, 0] != tu[:, 2])]
    # open edges (the lip slit, the neck) keep every vertex: the mouth's rim stays exact, no chords
    _, _, col = fast_simplification.simplify(pu, tu, target_reduction=1.0 - budget / len(tu),
                                             preserve_border=True, return_collapses=True)
    pts, faces, imap = replay_simplification(pu, tu, col)
    imap = np.asarray(imap).ravel()
    # each simplified point is one of the real vertices merged into it (the nearest), never a vertex
    # from elsewhere, so nothing bridges the lips where they touch
    ok = imap >= 0
    src, dst = np.nonzero(ok)[0], imap[ok]
    dist = np.linalg.norm(pu[src] - pts[dst], axis=1)
    order = np.lexsort((dist, dst))
    first = np.r_[True, dst[order][1:] != dst[order][:-1]]
    rep = np.full(len(pts), -1, np.int64)
    rep[dst[order][first]] = src[order][first]
    faces = faces[(rep[faces] >= 0).all(1)]
    out = used[rep[faces]]
    out = out[(out[:, 0] != out[:, 1]) & (out[:, 1] != out[:, 2]) & (out[:, 0] != out[:, 2])]
    first = np.unique(np.sort(out, axis=1), axis=0, return_index=True)[1]
    out = out[np.sort(first)].astype(np.uint32)
    _log(f"wireframe: {len(idx)} triangles simplified to {len(out)} in {time.monotonic() - t0:.1f}s")
    if path:
        np.save(path, out)
    return out


def _luma(img, uv):
    """Base-colour luminance (0..1) at each UV."""
    return _colors(img, uv) @ np.array([0.2126, 0.7152, 0.0722], np.float32)


def _colors(img, uv):
    """RGB (0..1) at each UV (nearest texel) from a QImage."""
    from PySide6.QtGui import QImage
    im = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = im.width(), im.height()
    a = np.frombuffer(im.constBits(), np.uint8).reshape(h, im.bytesPerLine())[:, : w * 4].reshape(h, w, 4)
    x = np.clip((uv[:, 0] % 1.0) * w, 0, w - 1).astype(np.int64)
    y = np.clip((uv[:, 1] % 1.0) * h, 0, h - 1).astype(np.int64)
    return a[y, x, :3].astype(np.float32) / 255.0


def regions(P, N, uv, base_img, eyes, eyeball=False, deltas=None, names=None):
    """Per-vertex region flags (uint8), the brow vertex count and the brow paint test (threshold on the
    base colour's luma, +1 brighter / -1 darker than it is brow) or None. eyes: one vertex-id array per eye
    (the eyeballs on raw heads, flagged EYEBALL; the blink patch on rigged heads, only to find the brows).
    The shader draws the brow per pixel with the same test in BROW_ZONE, so its edge is the paint's."""
    reg = np.zeros(len(P), np.uint8)
    eyes = [e for e in (eyes or []) if len(e)]
    if eyeball:
        for e in eyes:
            reg[e] |= EYEBALL
    if not eyes or base_img is None:
        return reg, 0, None
    tests = []
    # brows: rigged heads with brow morphs look only where those move (keeps hair out)
    brow_zone = None
    if deltas is not None and names:
        moved = [np.linalg.norm(deltas[names.index(n)], axis=1) for n in ("browDown", "browInnerUp") if n in names]
        if moved:
            m = np.max(moved, axis=0)
            brow_zone = m > 0.15 * m.max()
    luma = _luma(base_img, uv)
    n_brow = 0
    for e in eyes:
        c = P[e].mean(0)
        r = max(np.ptp(P[e, 0]), np.ptp(P[e, 1])) / 2.0
        win = ((np.abs(P[:, 0] - c[0]) < 2.2 * r) & (P[:, 1] > c[1] + 0.9 * r) & (P[:, 1] < c[1] + 3.6 * r)
               & (N[:, 2] > 0.15) & (P[:, 2] > c[2] - 2.0 * r) & (reg == 0))
        if not eyeball:
            win &= ~np.isin(np.arange(len(P)), e)
        if brow_zone is not None:
            win &= brow_zone
        ids = np.nonzero(win)[0]
        if len(ids) < 30:
            continue
        lw = luma[ids]
        med = np.median(lw)
        bright, dark = ids[lw > med + 0.22], ids[lw < med - 0.12]
        brow = bright if len(bright) >= len(dark) else dark
        test = (med + 0.07, 1.0) if len(bright) >= len(dark) else (med - 0.04, -1.0)   # low: thin paint stays brow
        if len(brow) < 0.03 * len(ids) or len(brow) > 0.6 * len(ids):
            continue                                         # nothing stands out: no brow here
        reg[brow] |= BROW
        # the zone the shader paints in: wider than the search window, so no brow end is cut off
        zone = ((np.abs(P[:, 0] - c[0]) < 3.4 * r) & (P[:, 1] > c[1] + 0.6 * r) & (P[:, 1] < c[1] + 4.4 * r)
                & (N[:, 2] > 0.0) & (P[:, 2] > c[2] - 2.5 * r) & ((reg & EYEBALL) == 0))
        if brow_zone is not None:
            zone &= brow_zone
        reg[zone] |= BROW_ZONE
        tests.append(test)
        n_brow += len(brow)
    if not tests:
        return reg, n_brow, None
    sign = 1.0 if sum(t[1] for t in tests) >= 0 else -1.0
    return reg, n_brow, (float(np.mean([t[0] for t in tests if t[1] == sign])), sign)


def blink_patch(deltas, names, blink):
    """Vertex ids the blink morph moves (its eye's lids)."""
    d = np.linalg.norm(deltas[names.index(blink)], axis=1)
    return np.nonzero(d > max(1e-6, 0.03 * d.max()))[0]


def _margin(x, y, dy, sign, nb):
    """One lid margin: per column across the eye, the vertices moved the most in direction sign (-1 down,
    +1 up). Returns (x, y, ids) per column, as the y-median of the column's top 10 % movers."""
    mv = sign * dy
    keep = mv > 0.5 * mv.max()
    if keep.sum() < 3:
        return None
    lo, hi = x[keep].min(), x[keep].max()
    edges = np.linspace(lo, hi, nb + 1)
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        sel = np.nonzero(keep & (x >= a) & (x <= b))[0]
        if len(sel) == 0:
            continue
        top = sel[mv[sel] >= mv[sel].max() - 0.1 * (mv[sel].max() - 0.5 * mv.max())]
        k = top[np.argsort(y[top])[len(top) // 2]]
        out.append(k)
    return np.array(out)


def _fit(s, v, deg):
    """Least-squares polynomial v(s), lowest power first, padded to 5 coefficients."""
    c = np.polynomial.polynomial.polyfit(s, v, deg)
    return np.r_[c, np.zeros(5 - len(c))]


def _paint_margins(P, uv, idx, base_img, emissive_img, o, ex, ey, hw, zr, cell=None):
    """Painted eyes: the eye opening as painted on the surface. Samples the surface densely around the eye
    (in the eye's frame), keeps what is not skin, takes the connected part around the iris and returns its
    top and bottom edge per column: ((x, y) upper, (x, y) lower) in the frame, or None."""
    from scipy import ndimage
    q = P - o
    X, Y, Z = q @ ex, q @ ey, q @ np.cross(ex, ey)
    near = (np.abs(X) < 2.0 * hw) & (np.abs(Y) < 1.4 * hw) & (Z > zr[0]) & (Z < zr[1])
    tri = idx[near[idx].all(1)]
    if len(tri) < 8:
        return None
    rng = np.random.default_rng(0)
    k = int(np.clip(1_500_000 // len(tri), 20, 2000))
    b = rng.random((len(tri), k, 2))
    flip = b.sum(-1) > 1
    b[flip] = 1 - b[flip]
    bc = np.stack([1 - b[..., 0] - b[..., 1], b[..., 0], b[..., 1]], -1)
    xs = (bc * X[tri][:, None, :]).sum(-1).ravel()
    ys = (bc * Y[tri][:, None, :]).sum(-1).ravel()
    suv = (bc[..., None] * uv[tri][:, None, :, :]).sum(2).reshape(-1, 2)
    col = _colors(base_img, suv)
    glow = _colors(emissive_img, suv).max(1) if emissive_img is not None else np.zeros(len(col))
    cell = cell or hw / 60.0
    gx = np.floor((xs + 2.0 * hw) / cell).astype(int)
    gy = np.floor((ys + 1.4 * hw) / cell).astype(int)
    W, H = int(4.0 * hw / cell) + 1, int(2.8 * hw / cell) + 1
    ok = (gx >= 0) & (gx < W) & (gy >= 0) & (gy < H)
    gx, gy, col, glow = gx[ok], gy[ok], col[ok], glow[ok]
    cnt = np.bincount(gy * W + gx, minlength=W * H).reshape(H, W)
    img = np.stack([np.bincount(gy * W + gx, col[:, c], minlength=W * H).reshape(H, W) for c in range(3)], -1)
    img /= np.maximum(cnt, 1)[..., None]
    gl = np.bincount(gy * W + gx, glow, minlength=W * H).reshape(H, W) / np.maximum(cnt, 1)
    have = cnt > 0
    # empty cells inside the sampled area take their nearest sampled neighbour's colour
    area = ndimage.binary_closing(have, iterations=3) & ndimage.binary_fill_holes(have)
    near_i = ndimage.distance_transform_edt(~have, return_distances=False, return_indices=True)
    img, gl = img[near_i[0], near_i[1]], gl[near_i[0], near_i[1]]
    have = area | have
    # skin: the colour of the outer ring of the sampled area
    yy, xx = np.mgrid[0:H, 0:W]
    ring = have & ((np.abs(xx * cell - 2.0 * hw) > 1.5 * hw) | (np.abs(yy * cell - 1.4 * hw) > 0.9 * hw))
    skin = np.median(img[ring], axis=0)
    # eye paint: what is not skin in shade. Lashes, liner and lid shadow are the skin colour darker (or no
    # colour at all): c ~ k * skin; the sclera is brighter than the skin; the iris and a socket's lining
    # carry a colour the skin does not; a glowing iris is emissive.
    k = np.clip((img @ skin) / (skin @ skin), 0.0, None)
    shade = np.linalg.norm(img - k[..., None] * skin, axis=-1)
    luma = img @ np.array([0.299, 0.587, 0.114])
    eye = have & ((gl > 0.35) | (luma > skin @ np.array([0.299, 0.587, 0.114]) + 0.12) | (shade > 0.10))
    eye = ndimage.binary_opening(eye, iterations=1)
    eye = ndimage.binary_closing(eye, iterations=2)
    lab, n = ndimage.label(eye)
    if n == 0:
        return None
    # the part with the iris: most glow / saturated colour, nearest the middle
    sat = img.max(-1) - img.min(-1)
    score = [((sat + gl) * (lab == i)).sum() / (1.0 + np.hypot(*(np.argwhere(lab == i).mean(0) - (H / 2, W / 2))) * 0.05)
             for i in range(1, n + 1)]
    blob = ndimage.binary_fill_holes(lab == 1 + int(np.argmax(score)))
    cols = np.nonzero(blob.any(0))[0]
    if len(cols) < 6:
        return None
    # the iris: the blob's most saturated / glowing cells; a circle of the same area at their centroid
    irisness = (sat + gl) * blob
    iris = irisness > 0.5 * np.percentile(irisness[blob], 95)
    iy, ix = np.nonzero(iris)
    iris_c = ((ix.mean() + 0.5) * cell - 2.0 * hw, (iy.mean() + 0.5) * cell - 1.4 * hw) if len(ix) else None
    iris_r = float(np.sqrt(len(ix) / np.pi) * cell) if len(ix) else None
    up = np.array([(c, blob[:, c].nonzero()[0].max() + 1.0) for c in cols])
    lo = np.array([(c, blob[:, c].nonzero()[0].min()) for c in cols])
    to = lambda a: (a[:, 0] * cell + cell / 2 - 2.0 * hw, a[:, 1] * cell - 1.4 * hw)
    return to(up), to(lo), iris_c, iris_r


def eye_shapes(P, N, deltas, names, specs, uv=None, idx=None, base_img=None, emissive_img=None):
    """Exact eye-opening shapes. specs: per eye (blink morph, in-between corrective morph or None, eyeball
    vertex ids or None, gaze joint slot or None). Returns a list of dicts for the renderer (see module doc)."""
    pv = np.polynomial.polynomial.polyval
    shapes = []
    for blink, mid, ball, slot in specs:
        if blink not in names:
            continue
        df = deltas[names.index(blink)].astype(np.float64)
        dm = deltas[names.index(mid)].astype(np.float64) if mid and mid in names else np.zeros_like(df)
        mag = np.linalg.norm(df, axis=1)
        patch = np.nonzero(mag > 0.03 * mag.max())[0]
        if len(patch) < 12:
            continue
        w = mag[patch]
        o = (P[patch] * w[:, None]).sum(0) / w.sum()
        en = (N[patch] * w[:, None]).sum(0)
        en /= np.linalg.norm(en)
        ex = np.array([1.0, 0.0, 0.0]) - en[0] * en
        ex /= np.linalg.norm(ex)
        ey = np.cross(en, ex)
        if ey[1] < 0:
            ey = -ey
        q = P[patch] - o
        x, y, z = q @ ex, q @ ey, q @ np.cross(ex, ey)
        dyf, dym = df[patch] @ ey, dm[patch] @ ey
        nb = int(np.clip(len(patch) // 25, 6, 40))
        up, lo = _margin(x, y, dyf, -1, nb), _margin(x, y, dyf, +1, nb)
        if up is None:
            continue
        strong = mag[patch] > 0.3 * mag.max()
        span = max(np.ptp(x[strong]), 1e-6) / 2
        # the opening's edges: from the blink's lid margins on a dense eyeball head (exact), from the paint
        # on a head whose eyes are painted on the surface (its mesh is too coarse to carry the lid line)
        painted = ball is None and uv is not None and idx is not None and base_img is not None
        pm = _paint_margins(P, uv, idx, base_img, emissive_img, o, ex, ey, span,
                            (z.min() - span, z.max() + 0.5 * span)) if painted else None
        if pm is not None:
            (ux, uy), (lx, ly), iris_c, iris_r = pm
            uf = um = np.zeros(len(ux))
            lf = lm = np.zeros(len(lx))
        else:
            ux, uy, uf, um = x[up], y[up], dyf[up], dym[up]
            if lo is None:                   # the lower lid does not move: it is where the upper one closes
                lx, ly, lf, lm = ux, uy + uf, np.zeros(len(up)), np.zeros(len(up))
            else:
                lx, ly, lf, lm = x[lo], y[lo], dyf[lo], dym[lo]
        deg = lambda n: 4 if n >= 20 else 3 if n >= 8 else 2
        lo_x = np.r_[ux, lx]
        xm, hw = (lo_x.min() + lo_x.max()) / 2, np.ptp(lo_x) / 2
        for _ in range(3):                   # refine the corners: where the two rest margins meet
            t0, b0 = _fit((ux - xm) / hw, uy, deg(len(ux))), _fit((lx - xm) / hw, ly, deg(len(lx)))
            dd = np.trim_zeros(t0 - b0, "b")
            if len(dd) < 2:
                break
            roots = np.polynomial.polynomial.polyroots(dd)
            roots = roots[np.abs(roots.imag) < 1e-9].real
            left, right = roots[(roots < 0) & (roots > -1.6)], roots[(roots > 0) & (roots < 1.6)]
            if not len(left) or not len(right):
                break
            l, r = left.max(), right.min()
            xm, hw = xm + hw * (l + r) / 2, hw * (r - l) / 2
        su, sl = (ux - xm) / hw, (lx - xm) / hw
        T0, B0 = _fit(su, uy, deg(len(ux))), _fit(sl, ly, deg(len(lx)))
        if pm is None:                       # closed: midway between where the two margins end up
            C = (T0 + _fit(su, uf, deg(len(ux))) + B0 + _fit(sl, lf, deg(len(lx)))) / 2
        else:                                # painted: the upper lid does most of the travel
            C = B0 + 0.35 * (T0 - B0)
        polys = [T0, B0, C, _fit(su, um, deg(len(ux))), _fit(sl, lm, deg(len(lx)))]
        o = o + ex * xm
        h0 = pv(0.0, T0) - pv(0.0, B0)
        shape = dict(blink=blink, mid=mid, o=o, ex=ex, ey=ey, en=en, hw=hw, polys=np.array(polys),
                     zmin=float(z.min() - 0.3 * hw), zmax=float(z.max() + 0.3 * hw),
                     cornea=(0.0, float(pv(0.0, T0) - h0 / 2), CORNEA * h0), slot=slot, ball=None,
                     margins=((ux - xm, uy), (lx - xm, ly)))
        # wires inside the socket (behind the lid rim) are not drawn: the rim's depth
        shape["rim_z"] = float(z[np.r_[up, lo]].mean()) if pm is None and lo is not None else shape["zmin"]
        if pm is not None and iris_c is not None:        # painted eyes: the cornea where the iris is painted
            shape["cornea"] = (float(iris_c[0] - xm), float(iris_c[1]), min(float(iris_r), 0.5 * h0))
        if ball is not None and len(ball) >= 10:        # the eyeball: a sphere; the cornea faces forward on it
            A = np.c_[2 * P[ball], np.ones(len(ball))]
            sol = np.linalg.lstsq(A, (P[ball] ** 2).sum(1), rcond=None)[0]
            c = sol[:3]
            shape["ball"] = (c, float(np.sqrt(sol[3] + c @ c)))
            zc, r = float((c - o) @ np.cross(ex, ey)), shape["ball"][1]   # the whole eyeball is in the band
            shape["zmin"], shape["zmax"] = min(shape["zmin"], zc - 1.2 * r), max(shape["zmax"], zc + 1.2 * r)
        shapes.append(shape)
    return shapes


def eye_fill_tris(P, idx, tris, shapes, reg=None):
    """Fill triangles: the wire mesh's, except on the eye openings and the brows, where the head's own
    (full detail, no holes from the simplification) triangles are used, so those shapes cover every pixel.
    Only there: the full-detail surface is not the simplified one, and elsewhere it would hide wires."""
    pv = np.polynomial.polynomial.polyval
    near = np.zeros(len(P), bool)
    if reg is not None and (reg & EYEBALL).any():         # eyeball heads: the eyeballs only (lids keep the
        near |= (reg & EYEBALL) > 0                       # simplified surface, or their wires would hide)
        shapes = []
    for e in shapes:
        q = P - e["o"]
        x, y, z = q @ e["ex"], q @ e["ey"], q @ np.cross(e["ex"], e["ey"])
        s, m = x / e["hw"], 0.12 * e["hw"]
        near |= ((np.abs(s) < 1.08) & (y < pv(s, e["polys"][0]) + m) & (y > pv(s, e["polys"][1]) - m)
                 & (z > e["zmin"]) & (z < e["zmax"]))
    if reg is not None and (reg & BROW).any():
        zone = np.nonzero(reg & BROW_ZONE)[0]
        reach = 0.01 * float(np.max(np.ptp(P, axis=0)))
        d, _ = cKDTree(P[reg & BROW > 0]).query(P[zone], distance_upper_bound=reach)
        near[zone[np.isfinite(d)]] = True
    if not near.any():
        return tris
    keep = tris[~near[tris].all(1)]
    full = idx[near[idx].any(1)]
    return np.r_[keep, full].astype(np.int64)


def brow_shapes(P, N, reg):
    """Exact brow outlines, in the same form as eye_shapes (no blink, no cornea): per brow (the BROW
    vertices left and right of the middle), its upper and lower edge as polynomials across it. The shader
    tests the rest position (before morphs), so the shape is fixed to the skin and follows every motion."""
    ids = np.nonzero(reg & BROW)[0]
    if len(ids) < 40:
        return []
    mid = np.median(P[ids, 0])
    out = []
    for side in (ids[P[ids, 0] < mid], ids[P[ids, 0] >= mid]):
        if len(side) < 20:
            continue
        o = P[side].mean(0)
        en = N[side].mean(0)
        en /= np.linalg.norm(en)
        ex = np.array([1.0, 0.0, 0.0]) - en[0] * en
        ex /= np.linalg.norm(ex)
        ey = np.cross(en, ex)
        if ey[1] < 0:
            ey = -ey
        q = P[side] - o
        x, y, z = q @ ex, q @ ey, q @ np.cross(ex, ey)
        # the brow's ends: where its columns thin out to stray points (paint specks, the gap between brows)
        nb = int(np.clip(len(side) // 30, 8, 48))
        lo, hi = np.percentile(x, 0.5), np.percentile(x, 99.5)
        cnt, ed = np.histogram(x, bins=nb, range=(lo, hi))
        dense = np.nonzero(cnt >= 0.25 * np.median(cnt[cnt > 0]))[0]
        lo, hi = ed[dense[0]], ed[dense[-1] + 1]
        xm, hw = (lo + hi) / 2, (hi - lo) / 2
        edges = np.linspace(lo, hi, nb + 1)
        cols = []
        for a, b in zip(edges[:-1], edges[1:]):
            sel = (x >= a) & (x <= b)
            if sel.sum() >= max(3, 0.25 * np.median(cnt[cnt > 0])):
                cols.append(((a + b) / 2, np.percentile(y[sel], 99), np.percentile(y[sel], 1)))
        if len(cols) < 6:
            continue
        c = np.array(cols)
        sc = (c[:, 0] - xm) / hw
        deg = 4 if len(c) >= 20 else 3
        T, B = _fit(sc, c[:, 1], deg), _fit(sc, c[:, 2], deg)
        z0 = np.zeros(5)
        out.append(dict(blink=None, mid=None, o=o + ex * xm, ex=ex, ey=ey, en=en, hw=hw,
                        polys=np.array([T, B, T, z0, z0]), zmin=float(z.min() - 0.3 * hw),
                        zmax=float(z.max() + 0.3 * hw), cornea=(0.0, 0.0, 0.0), slot=None, ball=None))
    return out
