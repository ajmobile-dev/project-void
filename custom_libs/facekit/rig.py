"""Face motion for a closed, unrigged head, built in memory from features.py (the GLB is never changed).

Each motion is a morph target (per-vertex position + normal offsets) handed to the renderer, which
already blends morph targets on the GPU. Side names follow the model: L = the model's left (+X).

The mouth is sculpted shut, so build() opens it in memory:
  - the triangles that bridge the lip seam are cut (made degenerate in the index buffer)
  - the hole is sealed by a generated mouth pocket whose rim is the cut edge itself, so there is no gap;
    its upper half stays with the head, its lower half follows the jaw; it is drawn on a black, AO = 0 texel
  - the lip edges roll inward as they part
Gaze turns each eyeball with an eye joint (eye_weights() below, posed by facekit.renderer). The onyx
eyeballs are smooth with no iris, so there it shows little; the viewer also draws the gaze overlay.

Driving: the "jaw_open" channel is staged by drive(): lips_part leads, then the jaw rotates.
"""
import numpy as np
from scipy import ndimage

TARGETS = ["blink_L", "blink_R", "blink_mid_L", "blink_mid_R", "jaw_open", "lips_part", "smile_L", "smile_R", "frown_L", "frown_R",
           "pucker", "brow_up_L", "brow_up_R", "brow_down", "mouth_close", "press"]

HINGE = np.array([0.0, 0.02, -0.02])    # jaw hinge (model units)
JAW_TH = 0.22                           # full jaw rotation (rad)
JAW_GLIDE = 0.045                       # forward glide of the jaw at full open
CUT_BAND = 0.012                        # seam band searched for bridging triangles
# pocket rings behind the lip edge: back (z), away from the seam (y), x scale
RING_DZ = [0.006, 0.016, 0.032, 0.052, 0.072, 0.090]
RING_DY = [0.004, 0.008, 0.012, 0.014, 0.014, 0.012]
RING_XS = [1.00, 0.98, 0.95, 0.90, 0.85, 0.80]
POCKET_COLS = 64


def drive(morphs):
    """Channel values -> target weights. jaw_open is staged: lips part first (0..0.25), the jaw follows."""
    m = dict(morphs)
    j = float(m.get("jaw_open", 0.0))
    lips = _sstep(0.0, 0.25, np.array(j)).item()
    m["lips_part"] = max(float(m.get("lips_part", 0.0)), lips)
    m["jaw_open"] = float(np.clip((j - 0.10) / 0.90, 0.0, 1.0))
    # mouth_close (ARKit's mouthClose): the share of the jaw's lip opening taken back, so jaw = mouth_close
    # seals the lips with the chin still down. Its target is the jaw's own lip motion reversed.
    seal = float(np.clip(m.get("mouth_close", 0.0) / j, 0.0, 1.0)) if j > 1e-4 else 0.0
    m["lips_part"] *= 1.0 - seal
    m["mouth_close"] = m["jaw_open"] * seal
    for tag in ("L", "R"):                    # blink: in-between corrective keeps the lids on the arc
        b = float(np.clip(m.get(f"blink_{tag}", 0.0), 0.0, 1.0))
        m[f"blink_mid_{tag}"] = 4.0 * b * (1.0 - b)
    return m


def _sstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _open(x, xc):
    """How far the lips part at column x: 1 in the middle, closing to rounded points at the corners."""
    return np.clip(1.0 - (np.abs(x) / xc) ** 3, 0.0, 1.0) * _sstep(xc, xc - 0.04, np.abs(x))


CORNER = 0.30                           # share of the jaw the mouth corners follow


# ---------------------------------------------------------------- eyes: blink
LID_UP = 0.45           # rad above the upper edge that the upper lid's motion fades over (to the fold)
LID_LO = 0.40           # rad below the lower edge that the lower lid's motion fades over
MEET = 0.22             # where the lids meet: share of the opening from the lower edge (more at the outer corner)
MEET_OUTER = 0.10
BALL_SINK = 0.18        # the eyeball inside the opening sinks by this share of its radius when shut
CORNER_X = 0.016        # how far past the eye's corners the corner tuck reaches
CORNER_SINK = 0.006     # how deep the corner wedge sinks when shut
MARGIN = 0.004          # rad: the margin roll's own depth at the meet line (lids just touch)
SLIT = 0.0              # half-gap left between the shut lids (rad x radius ~ a thin rim of light)


def edge_angles(P, eye, xq):
    """Angles (about the eye's horizontal axis) of the upper and lower opening edges at columns xq.
    The edges come from the eye's curves (lid_x, lid_top, lid_bottom); their depth is the front-most
    surface under each curve point."""
    from scipy.spatial import cKDTree
    cx, cy, cz = eye["centre"]
    lx = np.array(eye["lid_x"])
    sel = (np.abs(P[:, 0] - cx) < 0.16) & (np.abs(P[:, 1] - cy) < 0.12) & (P[:, 2] > cz)
    Q = P[sel]
    tree = cKDTree(Q[:, :2])
    out = []
    for key in ("lid_top", "lid_bottom"):
        y = np.array(eye[key])
        _, nn = tree.query(np.c_[lx, y], k=12)
        z = Q[nn, 2].max(1)
        th = np.arctan2(y - cy, z - cz)
        out.append(np.interp(xq, lx, ndimage.gaussian_filter1d(th, 1.5, mode="nearest")))
    return out


def _crease(x, th, ball, step=0.002):
    """Per vertex: the eyeball's highest and lowest angle in its column (smoothed), and the eyeball's x extent."""
    xb = x[ball]
    if not len(xb):
        return np.full(len(x), -9.0), np.full(len(x), 9.0), 0.0, 0.0
    cols = np.arange(xb.min(), xb.max() + step, step)
    k = np.clip(((xb - xb.min()) / step).round().astype(int), 0, len(cols) - 1)
    hi = np.full(len(cols), -np.inf)
    lo = np.full(len(cols), np.inf)
    np.maximum.at(hi, k, th[ball])
    np.minimum.at(lo, k, th[ball])
    ok = np.isfinite(hi)
    i = np.arange(len(cols))
    hi = np.interp(i, i[ok], hi[ok])
    lo = np.interp(i, i[ok], lo[ok])
    hi = ndimage.maximum_filter1d(hi, 3)                  # cover the jagged edge
    lo = ndimage.minimum_filter1d(lo, 3)
    hi = ndimage.gaussian_filter1d(hi, 1.0, mode="nearest")
    lo = ndimage.gaussian_filter1d(lo, 1.0, mode="nearest")
    # outside the eyeball's x range there is no crease: the curves alone decide
    out_u = np.interp(x, cols, hi, left=-9.0, right=-9.0)
    out_l = np.interp(x, cols, lo, left=9.0, right=9.0)
    return out_u, out_l, float(xb.min()), float(xb.max())


def fold_angles(x, th, rho, upper, te_u, lx):
    """Per vertex: the angle of the upper lid's fold in its column. Above the edge the lid skin keeps a
    nearly constant distance from the eye axis; the fold is where that distance jumps (the socket skin
    overhangs). Falls back to LID_UP above the edge."""
    cols = np.arange(lx.min(), lx.max() + 1e-9, 0.003)
    rel = np.full(len(cols), LID_UP)
    for i, c0 in enumerate(cols):
        m = upper & (np.abs(x - c0) < 0.0015)
        if m.sum() < 20:
            continue
        t = th[m] - te_u[m].mean()
        r = rho[m]
        base = np.median(r[(t > 0.02) & (t < 0.12)]) if ((t > 0.02) & (t < 0.12)).any() else None
        if base is None:
            continue
        above = (t > 0.08) & (t < 0.8) & (r > base + 0.012)
        if above.any():
            rel[i] = t[above].min()
    rel = ndimage.gaussian_filter1d(ndimage.median_filter(rel, 5, mode="nearest"), 2.0, mode="nearest")
    return te_u + np.interp(x, cols, rel)


def _blink(P, eye, debug=None):
    """Shut-eye shape for one eye -> (full delta, in-between corrective delta).

    Everything is worked in polar coordinates (angle th, distance rho) about the eye's horizontal axis
    (through the eyeball centre, along X), column by column:
      - the upper lid turns down to the meet line; the turn fades smoothly up to the brow, and the fold
        above the lid is smoothed toward a dome (no bunching)
      - the lower lid turns up to meet it, fading toward the cheek
      - the eyeball inside the opening is gathered to the meet line and sunk behind the lids
    The renderer blends morphs linearly, which would cut a chord through the eye at half-shut; the
    corrective holds the half-way pose on the arc (driven by 4 w (1 - w))."""
    cx, cy, cz = eye["centre"]
    R = eye["radius"]
    lx = np.array(eye["lid_x"])
    x, y, z = P[:, 0], P[:, 1], P[:, 2]
    th = np.arctan2(y - cy, z - cz)
    rho = np.hypot(y - cy, z - cz)
    zone = (x > lx.min() - 0.03) & (x < lx.max() + 0.03) & (z > cz - 0.01) & (np.abs(th) < 1.45) & (rho < R + 0.09)
    xi = np.clip(x, lx.min(), lx.max())
    te_u, te_l = edge_angles(P, eye, xi)
    te_u, te_l = np.maximum(te_u, te_l), np.minimum(te_u, te_l)
    on_sphere = np.abs(np.linalg.norm(P - eye["centre"], axis=1) - R) < 0.0012
    ball = zone & on_sphere & (th > te_l - 0.25) & (th < te_u + 0.25)
    lid = zone & ~ball
    # the real lid edges: where the eyeball sphere ends in each column. The lids' edges are taken as
    # whichever of curve and crease lies further out, so the shut lids always cover the whole eyeball.
    cr_u, cr_l, xa, xb = _crease(x, th, ball)
    lo_x, hi_x = min(lx.min(), xa), max(lx.max(), xb)
    # per column (2 mm), then smoothed along x so the switch between curve and crease leaves no kink
    xs = np.arange(lo_x - 0.03, hi_x + 0.03, 0.002)
    k = np.clip(np.round((x - xs[0]) / 0.002).astype(int), 0, len(xs) - 1)
    cu, cl = np.full(len(xs), -9.0), np.full(len(xs), 9.0)
    np.maximum.at(cu, k[zone], np.maximum(te_u, cr_u)[zone])
    np.minimum.at(cl, k[zone], np.minimum(te_l, cr_l)[zone])
    ok = (cu > -9) & (cl < 9)
    i = np.arange(len(xs))
    cu = ndimage.gaussian_filter1d(np.interp(i, i[ok], cu[ok]), 1.5, mode="nearest")
    cl = ndimage.gaussian_filter1d(np.interp(i, i[ok], cl[ok]), 1.5, mode="nearest")
    e_u, e_l = np.interp(x, xs, cu), np.interp(x, xs, cl)
    e_u, e_l = np.maximum(e_u, e_l), np.minimum(e_u, e_l)
    outer = np.clip(np.sign(cx) * (x - cx) / (0.5 * (hi_x - lo_x)), 0, 1)       # 0 centre .. 1 outer corner
    tm = e_l + (MEET + MEET_OUTER * outer) * (e_u - e_l)
    gap = SLIT / R
    mid = 0.5 * (e_u + e_l)
    # fade beyond the corners (no hard edge in x)
    dx = np.maximum(lo_x - x, 0) + np.maximum(x - hi_x, 0)
    wx = 1.0 - _sstep(0.0, 0.02, dx)
    # corner tuck: the light wedge past each corner sinks a little, leaving a soft crease
    th_end = np.where(x < 0.5 * (lo_x + hi_x), np.interp(lo_x, xs, 0.5 * (cu + cl)), np.interp(hi_x, xs, 0.5 * (cu + cl)))
    tuck = zone & (dx > 0) & ~ball
    wc = (1.0 - _sstep(0.0, CORNER_X, dx[tuck])) * (1.0 - _sstep(0.04, 0.14, np.abs(th[tuck] - th_end[tuck])))
    te_u, te_l = e_u, e_l

    def pose(f):
        """Positions with the eye shut by f (0..1), on the arc."""
        t2, r2 = th.copy(), rho.copy()
        up = lid & (th >= mid)
        # the lid skin between the edge and the fold turns down with a linear fall-off to 0 at the fold:
        # it stays a smooth shell round the eye and the fold stays where it is
        span = np.maximum(fold[up] - te_u[up], 0.05)
        g = np.clip((fold[up] - th[up]) / span, 0, 1) * wx[up]
        tgt = th[up] - g * (te_u[up] - tm[up] - MARGIN)
        roll = th[up] < te_u[up]                       # the margin's roll, between the midline and the edge
        q = (th[up][roll] - mid[up][roll]) / np.maximum(te_u[up][roll] - mid[up][roll], 1e-6)
        tgt[roll] = th[up][roll] + wx[up][roll] * (tm[up][roll] + q * MARGIN - th[up][roll])
        t2[up] = th[up] + f * (tgt - th[up])
        lo = lid & (th < mid)
        v = np.clip((te_l[lo] - th[lo]) / LID_LO, 0, 1)
        g = (1.0 - _sstep(0.0, 1.0, v)) * wx[lo]
        tgt = th[lo] + g * (tm[lo] - MARGIN - te_l[lo])
        roll = th[lo] > te_l[lo]
        q = (mid[lo][roll] - th[lo][roll]) / np.maximum(mid[lo][roll] - te_l[lo][roll], 1e-6)
        tgt[roll] = th[lo][roll] + wx[lo][roll] * (tm[lo][roll] - q * MARGIN - th[lo][roll])
        t2[lo] = th[lo] + f * (tgt - th[lo])
        # eyeball: the open part is gathered into the slit, the parts under the lids turn with them
        b = ball
        span = np.maximum(te_u[b] - te_l[b], 1e-6)
        s_ = np.clip((th[b] - te_l[b]) / span, 0, 1)
        tgt = np.where(th[b] < te_l[b], th[b] + (tm[b] - gap) - te_l[b],
                       np.where(th[b] > te_u[b], th[b] + (tm[b] + gap) - te_u[b], (tm[b] - gap) + s_ * 2 * gap))
        t2[b] = th[b] + f * wx[b] * (tgt - th[b])
        r2[b] = rho[b] * (1.0 - f * BALL_SINK)            # also at the corners, where the lids barely move
        r2[tuck] = r2[tuck] - f * CORNER_SINK * wc
        out = P.copy()
        out[:, 1] = cy + r2 * np.sin(t2)
        out[:, 2] = cz + r2 * np.cos(t2)
        return out

    fold = fold_angles(x, th, rho, lid & (th >= mid), te_u, lx)
    full = pose(1.0) - P
    half = pose(0.5) - P
    if debug is not None:
        debug.update(ball=ball, lid=lid, mid=mid, te_u=te_u, te_l=te_l, tm=tm, fold=fold, zone=zone)
    return full, half - 0.5 * full


# ---------------------------------------------------------------- mouth: seam, cut, pocket
def seam_line(P, feats):
    """Refined seam: the groove bottom (lowest z) per 4 mm column near the detected seam. -> (xs, ys, xc)"""
    seam = np.array(feats["seam"])
    sx, sy = seam[:, 0], seam[:, 1]
    xc = float(np.abs(sx).max())
    x, y, z = P[:, 0], P[:, 1], P[:, 2]
    band = (np.abs(y - np.interp(x, sx, sy)) < CUT_BAND) & (np.abs(x) < xc + 0.02) & (z > 0.3)
    xs = np.arange(-xc, xc + 1e-9, 0.004)
    ys = np.array([y[m][np.argmin(z[m])] if m.any() else np.interp(xb, sx, sy)
                   for xb, m in ((xb, band & (np.abs(x - xb) < 0.002)) for xb in xs)])
    ys = ndimage.gaussian_filter1d(ndimage.median_filter(ys, 5, mode="nearest"), 1.5, mode="nearest")
    return xs, ys, xc


def cut_seam(P, idx, xs, ys, xc):
    """Triangles bridging the seam (one vertex above it, one below, inside the mouth) and the two
    edge chains of the resulting slit, each sorted by x."""
    x, y, z = P[:, 0], P[:, 1], P[:, 2]
    d = y - np.interp(x, xs, ys)
    up = d > 0
    near = (np.abs(d) < CUT_BAND) & (np.abs(x) < xc) & (z > 0.3)
    u = up[idx]
    cut = near[idx].all(1) & u.any(1) & ~u.all(1)
    V = np.int64(len(P))

    def codes(tris):
        e = np.r_[tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]
        e.sort(1)
        return e[:, 0] * V + e[:, 1]
    touched = np.zeros(len(P), bool)
    touched[idx[cut].ravel()] = True
    kept = ~cut & touched[idx].any(1)
    bnd = np.intersect1d(codes(idx[cut]), codes(idx[kept]))
    bv = np.unique(np.r_[bnd // V, bnd % V])
    upper = bv[up[bv]]
    lower = bv[~up[bv]]
    return cut, d, up, upper[np.argsort(P[upper, 0])], lower[np.argsort(P[lower, 0])]


def _zipper(a, xa, b, xb):
    """Triangle strip between two x-sorted vertex rows."""
    tris, i, j = [], 0, 0
    while i < len(a) - 1 or j < len(b) - 1:
        if j == len(b) - 1 or (i < len(a) - 1 and xa[i + 1] <= xb[j + 1]):
            tris.append((a[i], a[i + 1], b[j]))
            i += 1
        else:
            tris.append((a[i], b[j + 1], b[j]))
            j += 1
    return tris


def pocket(P, upper, lower, base):
    """Mouth pocket geometry. Rim = copies of the slit's edge vertices; then rings that roll in behind
    each lip; a back wall joins the deepest rings; side walls close the corners; a midline membrane
    (x = 0, edge-on from the front) keeps the gap between the lips black in profile.
    Returns (positions, triangles with indices offset by `base`, per-vertex source dict)."""
    K, M = len(RING_DZ), POCKET_COLS
    xr0 = max(P[upper, 0].min(), P[lower, 0].min())
    xr1 = min(P[upper, 0].max(), P[lower, 0].max())
    xj = np.linspace(xr0, xr1, M)
    verts, src = [], []                      # src: (vertex id or -1, side 0/1, ring k, source x)

    def add(p, s_):
        verts.append(np.atleast_2d(p))
        src.extend(s_)
        return sum(len(v) for v in verts) - len(p) + np.arange(len(p))

    def column(chain, sign, xq, k, side):
        r = np.c_[xq, np.interp(xq, P[chain, 0], P[chain, 1]), np.interp(xq, P[chain, 0], P[chain, 2])]
        if k:
            r = np.c_[r[:, 0] * RING_XS[k - 1], r[:, 1] + sign * RING_DY[k - 1], r[:, 2] - RING_DZ[k - 1]]
        return add(r, [(-1, side, k, xv) for xv in xq])
    u0 = add(P[upper], [(v, 0, 0, P[v, 0]) for v in upper])
    l0 = add(P[lower], [(v, 1, 0, P[v, 0]) for v in lower])
    U = [None] + [column(upper, +1, xj, k, 0) for k in range(1, K + 1)]
    L = [None] + [column(lower, -1, xj, k, 1) for k in range(1, K + 1)]
    tris = []
    tris += _zipper(u0, P[upper, 0], U[1], xj * RING_XS[0])
    tris += _zipper(l0, P[lower, 0], L[1], xj * RING_XS[0])
    for R_ in (U, L):
        for k in range(1, K):
            a, b = R_[k], R_[k + 1]
            for j in range(M - 1):
                tris += [(a[j], a[j + 1], b[j + 1]), (a[j], b[j + 1], b[j])]
    a, b = U[K], L[K]
    for j in range(M - 1):
        tris += [(a[j], a[j + 1], b[j + 1]), (a[j], b[j + 1], b[j])]
    for end, j in ((0, 0), (-1, M - 1)):
        ue = [u0[end]] + [U[k][j] for k in range(1, K + 1)]
        le = [l0[end]] + [L[k][j] for k in range(1, K + 1)]
        for k in range(K):
            tris += [(ue[k], le[k], ue[k + 1]), (le[k], le[k + 1], ue[k + 1])]
    # midline membrane: the x = 0 cross-section of the pocket, closed across the lip gap
    x0 = np.array([0.0])
    ue = [column(upper, +1, x0, k, 0)[0] for k in range(K + 1)]
    le = [column(lower, -1, x0, k, 1)[0] for k in range(K + 1)]
    for k in range(K):
        tris += [(ue[k], le[k], ue[k + 1]), (le[k], le[k + 1], ue[k + 1])]
    return np.concatenate(verts), np.array(tris, np.int64) + base, src


def _jaw(Q, w):
    """Jaw rotation about the hinge plus a forward glide, scaled per point by w."""
    c, s = np.cos(JAW_TH), np.sin(JAW_TH)
    rot = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    return ((Q - HINGE) @ rot.T + HINGE - Q + [0.0, 0.0, JAW_GLIDE]) * w[:, None]


def _jaw_weight(x, y, z, d, up, xc):
    """0 on the upper face, except the mouth corners, which follow the jaw by CORNER. Inside the mouth
    the lower lip edge moves by CORNER + (1 - CORNER) * opening, reaching 1 at 7 cm under the seam; past
    the corners the boundary climbs toward the ear. Fades at the ears and the neck. Continuous at |x| = xc."""
    ax = np.abs(x)
    c = CORNER + (1.0 - CORNER) * _open(x, xc)
    base = _sstep(0.0, 0.07, -d)
    top = 1.0 - _sstep(0.0, 0.04, d)                      # upper-lip share near the corners
    inside = np.where(up, CORNER * (1.0 - _open(x, xc)) * top, c + (1.0 - c) * base)
    b = _sstep(0.0, 0.07, -(d - 0.25 * np.maximum(ax - xc, 0.0)))
    g = np.exp(-((np.maximum(ax - xc, 0.0) / 0.03) ** 2)) * top
    outside = b + (1.0 - b) * CORNER * g
    w = np.where(ax < xc, inside, outside)
    return w * (1.0 - _sstep(0.28, 0.44, ax)) * _sstep(-0.78, -0.58, y) * _sstep(-0.05, 0.10, z)


def _vertex_normals(Q, tris, n):
    acc = np.zeros((n, 3))
    fn = np.cross(Q[tris[:, 1]] - Q[tris[:, 0]], Q[tris[:, 2]] - Q[tris[:, 0]])
    for k in range(3):
        np.add.at(acc, tris[:, k], fn)
    return acc / np.maximum(np.linalg.norm(acc, axis=1, keepdims=True), 1e-12)


def morph_slice(Pa, ia, dd, ref=None):
    """One target's rows for the renderer: [V, 2, 4] float32 (position delta, normal delta).
    ref: for an in-between corrective, the full target's delta; its normal delta is then taken
    against the linear blend of rest and full, so rest + w full + 4w(1-w) corr shades right at w = 0.5."""
    out = np.zeros((len(Pa), 2, 4), np.float32)
    out[:, 0, :3] = dd
    moved = np.abs(dd).max(1) > 1e-7
    if ref is not None:
        moved |= np.abs(ref).max(1) > 1e-7
    if not moved.any():
        return out
    sub = ia[moved[ia].any(1)]                            # only re-shade what moved
    used = np.zeros(len(Pa), bool)
    used[sub.ravel()] = True
    n0 = _vertex_normals(Pa, sub, len(Pa))
    if ref is None:
        n1 = _vertex_normals(Pa + dd, sub, len(Pa))
        out[used, 1, :3] = (n1 - n0)[used]
    else:
        nf = _vertex_normals(Pa + ref, sub, len(Pa))
        nh = _vertex_normals(Pa + 0.5 * ref + dd, sub, len(Pa))
        out[used, 1, :3] = (nh - 0.5 * (n0 + nf))[used]
    return out


def blink_slices(Pa, ia, eye):
    """Rebuild one eye's blink and corrective rows (e.g. after its curves were edited). Pa: every vertex
    the renderer has (head + pocket); the pocket does not take part in the blink."""
    full, corr = _blink(Pa, eye)
    return morph_slice(Pa, ia, full), morph_slice(Pa, ia, corr, full)


def build(P, idx, feats):
    """-> dict: names, deltas[T, V+B, 2, 4] float32, idx (cut, with the pocket appended), pocket_pos,
    pocket_normals (B rows appended after the head's V vertices), info."""
    V = len(P)
    x, y, z = P[:, 0], P[:, 1], P[:, 2]
    xs, ys, xc = seam_line(P, feats)
    cut, dist_seam, up, upper, lower = cut_seam(P, idx, xs, ys, xc)
    corner_y = {+1: float(ys[-1]), -1: float(ys[0])}
    front = _sstep(0.10, 0.25, z)
    in_mouth = 1.0 - _sstep(xc - 0.01, xc + 0.03, np.abs(x))
    mouthcol = (np.abs(x) < xc) & front.astype(bool)
    op = _open(x, xc) * mouthcol
    eyes = {"R": feats["eyes"][0], "L": feats["eyes"][1]}

    pos = {}
    pos["blink_L"], pos["blink_mid_L"] = _blink(P, eyes["L"])
    pos["blink_R"], pos["blink_mid_R"] = _blink(P, eyes["R"])

    # lip edges: roll in (back) and away from the slit, strongest at the cut edge
    edge = (1.0 - _sstep(0.0, 0.016, np.abs(dist_seam))) * op
    sgn = np.where(up, 1.0, -1.0)

    # lips_part (first stage): upper lip up 1 cm, lower down 1.6 cm in the middle, corners stay closed
    d = np.zeros_like(P)
    fu = (1.0 - _sstep(0.0, 0.05, dist_seam)) * up
    fl = (1.0 - _sstep(0.0, 0.06, -dist_seam)) * ~up
    d[:, 1] = (0.010 * fu - 0.016 * fl) * op + 0.002 * sgn * edge
    d[:, 2] = -0.005 * edge
    pos["lips_part"] = d

    # jaw_open (second stage): rotate + glide everything under the seam; lower lip pushed forward,
    # upper lip edge curls up and in
    w = _jaw_weight(x, y, z, dist_seam, up, xc)
    d = _jaw(P, w)
    t = np.clip(-dist_seam / 0.09, 0.0, 1.0)
    d[:, 2] += 0.014 * np.sin(np.pi * t) ** 2 * op * ~up
    d[:, 1] += np.where(up, 0.006, -0.003) * edge
    d[:, 2] -= np.where(up, 0.010, 0.006) * edge
    pos["jaw_open"] = d

    # mouth_close: the jaw's motion of the lips undone (lower lip back up to the upper, upper lip's curl
    # undone); the chin below still drops, so the skin under the lower lip stretches. Corners included.
    cols = 1.0 - _sstep(xc - 0.005, xc + 0.03, np.abs(x))
    lip_lo = (1.0 - _sstep(0.015, 0.045, -dist_seam)) * ~up
    lip_up = (1.0 - _sstep(0.0, 0.03, dist_seam)) * up
    pos["mouth_close"] = -d * ((lip_lo + lip_up) * cols * front)[:, None]

    # press (M, B, P): both lips squeezed toward the seam and back against the teeth, a little wider, the
    # corners tucked in; the vermilion thins (the Meshy target: lips sealed and pressed, jaw closed)
    sig = np.where(up, 0.013, 0.022)                      # the lower lip is the fuller one
    wpr = np.exp(-((dist_seam / sig) ** 2)) * (1.0 - _sstep(xc - 0.005, xc + 0.02, np.abs(x))) * front
    wcn = np.exp(-(((np.abs(x) - xc) / 0.012) ** 2 + (dist_seam / 0.012) ** 2)) * front
    pos["press"] = np.c_[0.08 * x * wpr - 0.005 * np.sign(x) * wcn, -0.50 * dist_seam * wpr,
                         -0.008 * wpr - 0.004 * wcn]

    for side, tag in ((+1, "L"), (-1, "R")):
        cxy = np.array([side * xc, corner_y[side]])
        wc = np.exp(-(((x - cxy[0]) ** 2 + (y - cxy[1]) ** 2) / (2 * 0.035 ** 2))) * front
        pos[f"smile_{tag}"] = np.c_[side * 0.020 * wc, 0.030 * wc, -0.008 * wc]
        pos[f"frown_{tag}"] = np.c_[side * 0.006 * wc, -0.026 * wc, np.zeros(V)]

    wp = np.exp(-((x / (xc + 0.02)) ** 4)) * np.clip(1.0 - np.abs(dist_seam) / 0.07, 0, 1) * front
    pos["pucker"] = np.c_[-0.45 * x * wp, -0.3 * dist_seam * wp, 0.040 * wp]

    for tag in ("L", "R"):
        ex, ey, _ = eyes[tag]["centre"]
        wb = np.exp(-(((x - ex) / 0.11) ** 2 + ((y - (ey + 0.14)) / 0.055) ** 2)) * front
        pos[f"brow_up_{tag}"] = np.c_[np.zeros(V), 0.035 * wb, 0.003 * wb]
    wd = sum(np.exp(-(((x - eyes[t]["centre"][0]) / 0.11) ** 2 + ((y - (eyes[t]["centre"][1] + 0.13)) / 0.055) ** 2))
             for t in ("L", "R")) * front
    pos["brow_down"] = np.c_[-0.08 * x * wd, -0.020 * wd, 0.004 * wd]
    del in_mouth

    # ---- pocket: appended vertices, with deltas taken from the lip edge and fading toward the back
    bpos, btris, src = pocket(P, upper, lower, V)
    B = len(bpos)
    vid, side, ring, sx = (np.array(c) for c in zip(*src))
    copy = vid >= 0
    fade = ring / len(RING_DZ)
    wcol = CORNER + (1.0 - CORNER) * _open(sx, xc)
    jaw_deep = _jaw(bpos, wcol + (1.0 - wcol) * 0.35)
    bdel = {}
    for name, dv in pos.items():
        out = np.zeros((B, 3))
        out[copy] = dv[vid[copy]]
        for sd, chain in ((0, upper), (1, lower)):
            sel = ~copy & (side == sd)
            r = np.c_[[np.interp(sx[sel], P[chain, 0], dv[chain, c]) for c in range(3)]].T
            r *= (1.0 - fade[sel])[:, None]
            if name == "jaw_open" and sd == 1:
                r += jaw_deep[sel] * fade[sel][:, None]
            out[sel] = r
        bdel[name] = out

    Pa = np.r_[P, bpos]
    ia = idx.copy()
    ia[cut] = ia[cut][:, :1]                              # degenerate: all three corners on one vertex
    ia = np.r_[ia, btris]
    deltas = np.zeros((len(TARGETS), V + B, 2, 4), np.float32)
    for t, name in enumerate(TARGETS):
        dd = np.r_[pos[name], bdel[name]]
        ref = np.r_[pos["blink_" + name[-1]], bdel["blink_" + name[-1]]] if name.startswith("blink_mid") else None
        deltas[t] = morph_slice(Pa, ia, dd, ref)
    # pocket rest normals from its own faces (the shader flips back faces; it is drawn black anyway)
    nrm = np.zeros_like(bpos)
    fn = np.cross(Pa[btris[:, 1]] - Pa[btris[:, 0]], Pa[btris[:, 2]] - Pa[btris[:, 0]])
    for k in range(3):
        np.add.at(nrm, btris[:, k] - V, np.where((btris[:, k] >= V)[:, None], fn, 0))
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
    info = dict(cut=int(cut.sum()), upper=len(upper), lower=len(lower), pocket_verts=B, pocket_tris=len(btris),
                seam_xs=xs, seam_ys=ys, xc=xc)
    return dict(names=TARGETS, deltas=deltas, idx=ia, pocket_pos=bpos, pocket_normals=nrm, info=info)


EYE_FADE = (0.002, 0.010)      # eyeball vertices this far inside the opening outline (x, y) turn fully


def eye_weights(P, eye, tol=0.0012):
    """Skin weight of each vertex on one eye joint: the eyeball surface inside the opening, fading to 0
    toward the outline so the lids stay put. -> float array [V]."""
    from matplotlib.path import Path
    from scipy.spatial import cKDTree
    c, R = np.array(eye["centre"]), float(eye["radius"])
    on = (np.abs(np.linalg.norm(P - c, axis=1) - R) < tol) & (P[:, 2] > c[2])
    ring = np.array(eye["outline"])[:, :2]
    w = np.zeros(len(P))
    ids = np.nonzero(on)[0]
    if not len(ids):
        return w
    inside = Path(ring).contains_points(P[ids, :2])
    dense = np.concatenate([np.linspace(a, b, 8, endpoint=False) for a, b in zip(ring, np.roll(ring, -1, 0))])
    d, _ = cKDTree(dense).query(P[ids, :2])
    w[ids] = inside * _sstep(EYE_FADE[0], EYE_FADE[1], d)
    return w
