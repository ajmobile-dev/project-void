"""Find the face's movable features from the mesh shape alone (the GLB is never changed).

The onyx head is one closed mesh: no eye nodes, no mouth opening, no rig. What it does have is
sculpted detail, so this module reads that:
  - a front depth map of the face (head faces +Z, Y up)
  - eye openings: the closed crease ring around each eyeball (strong concave curvature)
  - eyeballs: a sphere fitted to the mesh inside each opening -> centre ("ball point") and radius
  - lip seam: the concave groove between the lips, one point per column, corners at its ends
Results are cached as JSON in ~/.cache/facekit/ (or $FACEKIT_CACHE) keyed by the GLB's size and mtime.
"""
import json
import os
import struct

import numpy as np
from scipy import ndimage
from scipy.interpolate import griddata

CACHE = os.environ.get("FACEKIT_CACHE", os.path.join(os.path.expanduser("~"), ".cache", "facekit"))
X0, X1, Y0, Y1, C = -0.45, 0.45, -0.45, 0.45, 0.0015     # face window (model units) and grid cell


def read_glb(path):
    """Positions, normals and triangle indices of the first primitive, as the file stores them."""
    data = open(path, "rb").read()
    jl = struct.unpack_from("<I", data, 12)[0]
    g = json.loads(data[20:20 + jl])
    base = 20 + jl + 8

    def read(i):
        a = g["accessors"][i]
        v = g["bufferViews"][a["bufferView"]]
        dt = {5126: np.float32, 5125: np.uint32, 5123: np.uint16}[a["componentType"]]
        n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[a["type"]]
        return np.frombuffer(data, dt, a["count"] * n, base + v.get("byteOffset", 0) + a.get("byteOffset", 0)).reshape(-1, n)

    pr = g["meshes"][0]["primitives"][0]
    return (read(pr["attributes"]["POSITION"]).astype(np.float64),
            read(pr["attributes"]["NORMAL"]).astype(np.float64),
            read(pr["indices"]).reshape(-1, 3).astype(np.int64))


def depth_grid(P, N):
    sel = (P[:, 0] > X0) & (P[:, 0] < X1) & (P[:, 1] > Y0) & (P[:, 1] < Y1) & (N[:, 2] > 0.05) & (P[:, 2] > 0.2)
    nx, ny = int((X1 - X0) / C), int((Y1 - Y0) / C)
    gx, gy = np.meshgrid(X0 + C * np.arange(nx), Y1 - C * np.arange(ny))
    Z = griddata(P[sel, :2], P[sel, 2], (gx, gy), method="linear")
    return np.where(np.isnan(Z), np.nanmin(Z), Z), gx, gy


def _px(x, y):
    return int(round((Y1 - y) / C)), int(round((x - X0) / C))       # row, col


def _fit_sphere(pts):
    A = np.c_[2 * pts, np.ones(len(pts))]
    sol = np.linalg.lstsq(A, (pts ** 2).sum(1), rcond=None)[0]
    c = sol[:3]
    return c, float(np.sqrt(sol[3] + c @ c))


def find_eye(lap, Z, gx, gy, P, side):
    """side -1 = model's right (screen left), +1 = model's left."""
    xa, xb = sorted((side * 0.08, side * 0.38))
    r0, c0 = _px(xa, 0.40)
    r1, c1 = _px(xb, 0.10)
    win = lap[r0:r1, c0:c1]
    T = np.percentile(win, 99.0) * 0.30
    crease = win > T
    inside, n = ndimage.label(~crease)
    sizes = ndimage.sum(np.ones_like(win), inside, range(1, n + 1))
    # the opening: the enclosed (not touching the window edge) region with the largest area
    edge = set(np.unique(np.r_[inside[0], inside[-1], inside[:, 0], inside[:, -1]]))
    cands = [(sizes[i - 1], i) for i in range(1, n + 1) if i not in edge]
    _, lab = max(cands)
    mask = np.zeros_like(Z, bool)
    mask[r0:r1, c0:c1] = ndimage.binary_fill_holes(inside == lab)
    mask = ndimage.binary_dilation(mask, iterations=2)             # out to the middle of the crease line
    # outline, ordered by angle around the opening's centroid
    ring = mask & ~ndimage.binary_erosion(mask)
    ys, xs = gy[ring], gx[ring]
    cx, cy = xs.mean(), ys.mean()
    order = np.argsort(np.arctan2(ys - cy, xs - cx))
    outline = np.c_[xs[order], ys[order]]
    # eyeball: sphere through the mesh inside the (eroded) opening
    core = ndimage.binary_erosion(mask, iterations=6)
    cols = np.clip(((P[:, 0] - X0) / C).round().astype(int), 0, mask.shape[1] - 1)
    rows = np.clip(((Y1 - P[:, 1]) / C).round().astype(int), 0, mask.shape[0] - 1)
    inwin = (P[:, 0] > X0) & (P[:, 0] < X1) & (P[:, 1] > Y0) & (P[:, 1] < Y1) & (P[:, 2] > 0.2)
    ball = inwin & core[rows, cols]
    centre, radius = _fit_sphere(P[ball])
    # top / bottom of the opening per column (for the lids)
    colmask = mask.any(0)
    cols_i = np.nonzero(colmask)[0]
    top = np.array([gy[np.nonzero(mask[:, c])[0].min(), c] for c in cols_i])
    bot = np.array([gy[np.nonzero(mask[:, c])[0].max(), c] for c in cols_i])
    outline_z = [float(Z[_px(x, y)]) for x, y in outline]
    return dict(centre=centre.tolist(), radius=radius,
                outline=[[float(x), float(y), z] for (x, y), z in zip(outline, outline_z)],
                lid_x=gx[0, cols_i].tolist(), lid_top=top.tolist(), lid_bottom=bot.tolist(),
                ball_vertices=int(ball.sum()))


def find_seam(lap, Z, gx, gy):
    r0, c0 = _px(-0.24, -0.10)
    r1, c1 = _px(0.24, -0.34)
    win = lap[r0:r1, c0:c1]
    T = np.percentile(win, 99.5) * 0.25
    best = win.argmax(0)
    strong = win[best, np.arange(win.shape[1])] > T
    # keep the longest run of strong columns (the seam), drop isolated hits
    lab, n = ndimage.label(strong)
    run = lab == (np.bincount(lab.ravel())[1:].argmax() + 1)
    cols = np.nonzero(run)[0]
    rows = ndimage.median_filter(best[cols], size=9)
    pts = [[float(gx[0, c0 + c]), float(gy[r0 + r, 0]), float(Z[r0 + r, c0 + c])] for c, r in zip(cols, rows)]
    return pts


def compute(path):
    P, N, _ = read_glb(path)
    Z, gx, gy = depth_grid(P, N)
    lap = ndimage.gaussian_laplace(Z, 1.5)
    eyes = [find_eye(lap, Z, gx, gy, P, s) for s in (-1, +1)]
    seam = find_seam(lap, Z, gx, gy)
    return dict(source=os.path.basename(path), eyes=eyes, seam=seam,
                bounds=[P.min(0).tolist(), P.max(0).tolist()])


def load(path):
    st = os.stat(path)
    cache = os.path.join(CACHE, f"{os.path.basename(path)}.{st.st_size}.{int(st.st_mtime)}.features.json")
    if os.path.isfile(cache):
        return json.load(open(cache))
    feats = compute(path)
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    json.dump(feats, open(cache, "w"))
    return feats


if __name__ == "__main__":
    import sys
    f = compute(sys.argv[1])
    for e in f["eyes"]:
        print("eye centre", np.round(e["centre"], 4), "R", round(e["radius"], 4), "outline pts", len(e["outline"]),
              "ball verts", e["ball_vertices"])
    s = np.array(f["seam"])
    print("seam pts", len(s), "x", s[:, 0].min().round(3), s[:, 0].max().round(3), "y", s[:, 1].min().round(3), s[:, 1].max().round(3))
