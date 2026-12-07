# `/python/cleanup` — Defect Markup & Drop-In Patch Spec (`Screencast_20261207_050939.webm`)

**Marked-Up Evidence Saved in `/python/cleanup/`:**
- `cleanup_overview_sheet.png` — 5×2 annotated sheet of all 10 defect frames
- `cleanup_zooms_sheet.png` — 3×2 pixel-exact 2× macro zoom sheet (`BUG-1`..`BUG-6`)
- `annotated/01_00m02.00s_...png` .. `annotated/10_00m30.00s_...png`
- `zooms/zoom_01_BUG1_...png` .. `zooms/zoom_06_BUG6_...png`
- `raw/01_00m02.00s_...png` .. `raw/10_00m30.00s_...png`

---

## BUG-1 — Lower-Lip Vertical Cleft & Profile Bulge on `mouthPucker` / `OO` (`00:15.50`, `00:19.50`, `00:10.00`)
**Frames:** `annotated/04_00m15.50s_pucker_lower_lip_vertical_cleft.png`, `annotated/06_00m19.50s_pucker_cleft_repeat_repro.png`, `annotated/03_00m10.00s_left_profile_lip_bulge_lobe_notch_bangs.png`, `zooms/zoom_01_BUG1_pucker_lower_lip_cleft_15.50s.png`

- **Root Cause:** `mouthPucker` compresses X inward by up to 56% while driving `-0.022 * S * L` forward protrusion and `(crease_z(p.x) - p.z) * 0.25 * L` vertical pull across the thick lower lip, which buckles the center of the lower lip into a vertical V-cleft when `DOC_LIPS["OO"]` stacks `mouthPucker: 0.95` with `mouthFunnel: 0.25`.
- **Exact File & Line Numbers:**
  - `/python/workspace/meshy_handoff/tools/build_head_avatar.py`: lines `1265–1289`
  - `/python/workspace/meshy_visemes.py`: lines `66–72`
- **Raw Code Replacement Block (`/python/workspace/meshy_handoff/tools/build_head_avatar.py:1265-1289`):**

```python
eye_by_name = {e["name"]: e for e in EYES}


def _mouth_pucker_delta(p, L, U, N):
    dx = p.x - X_MID
    u = min(1.0, abs(dx) / max(HALF_W, 1e-6))
    # Attenuate lateral compression near X_MID so lower lip never buckles into a vertical center cleft.
    squeeze = (0.20 + 0.16 * smoothstep(0.28, 0.88, u)) * smoothstep(0.06, 0.24, u)
    protrude = -0.015 * S * L * (0.55 + 0.45 * taper(p.x))
    z_pull = (crease_z(p.x) - p.z) * (0.14 if U < 0.5 else 0.18) * L * (0.45 + 0.55 * taper(p.x))
    return (-squeeze * dx * L, protrude, z_pull)


def _mouth_funnel_delta(p, L, U, N):
    dx = p.x - X_MID
    u = min(1.0, abs(dx) / max(HALF_W, 1e-6))
    squeeze = 0.18 * smoothstep(0.08, 0.30, u)
    protrude = -0.012 * S * L * (0.55 + 0.45 * taper(p.x))
    z_sep = (0.010 * U - 0.011 * (1.0 - U)) * S * L * taper(p.x)
    return (-squeeze * dx * L, protrude, z_sep)


shapes = [
    ("jawOpen", jaw_open),
    ("mouthFunnel", make_shape(lips_shape(_mouth_funnel_delta))),
    ("mouthPucker", make_shape(lips_shape(_mouth_pucker_delta))),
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
```

- **Raw Code Replacement Block (`/python/workspace/meshy_visemes.py:66-72`):**

```python
DOC_LIPS = {
    "SIL": {}, "MBP": {},
    "FV": {"mouthFrown": 0.22}, "TH": {"mouthSmile": 0.15}, "TDNL": {"mouthSmile": 0.15},
    "SZ": {"mouthSmile": 0.30}, "SHCH": {"mouthFunnel": 0.55, "mouthPucker": 0.25}, "KGNG": {"mouthSmile": 0.10},
    "ER": {"mouthFunnel": 0.40, "mouthPucker": 0.30}, "UH": {"mouthFunnel": 0.10}, "AA": {"mouthFunnel": 0.15},
    "EE": {"mouthSmile": 0.80}, "OO": {"mouthPucker": 0.72, "mouthFunnel": 0.20}, "OH": {"mouthFunnel": 0.65},
}
```

---

## BUG-2 — Eye Blink / Squint / Wide Grabs & Tears Hanging Bangs Strand (`00:21.00`)
**Frames:** `annotated/07_00m21.00s_blink_tears_hanging_bangs.png`, `zooms/zoom_02_BUG2_blink_tears_bangs_21.00s.png`

- **Root Cause:** `eye_region()` fails to exclude `is_hair[i]`, causing `eyeBlinkLeft`, `eyeBlinkRight`, `eyeSquint`, and `eyeWide` to displace 32–77 hanging bang vertices by up to `0.028` units downward during blinks.
- **Exact File & Line Numbers:** `/python/workspace/meshy_handoff/tools/build_head_avatar.py`: lines `1167–1179`
- **Raw Code Replacement Block:**

```python
def eye_region(i, p, eye, up_extent, down_extent, rx_scale=1.35):
    if i in teeth_idx or i in cavity_idx or is_hair[i] or bangs_w[i] > 0.01:
        return 0.0, 0
    cx, cy, cz = eye["centre"]
    rx, rz = eye["radii"]
    if p.y > cy + 0.06 or p.y < cy - 0.018:
        return 0.0, 0
    line = cz - 0.2 * rz
    dz = p.z - line
    ext = up_extent if dz >= 0 else down_extent
    r = math.hypot((p.x - cx) / (rx * rx_scale), dz / (rz * ext))
    return 1.0 - smoothstep(0.55, 1.0, r), (1 if dz >= 0 else -1)
```

---

## BUG-3 — Right Ear Helix Dark Specks, Fold Crease & Missed `ear_right` Unwrap Mask (`00:25.00`, `00:27.00`, `00:30.00`)
**Frames:** `annotated/08_00m25.00s_right_ear_helix_specks_hairline_neck_gloss.png`, `annotated/09_00m27.00s_right_ear_dark_spots_crease_neck_sheen.png`, `annotated/10_00m30.00s_right_ear_rear_spots_and_neck_band.png`, `zooms/zoom_03_BUG3_right_ear_helix_specks_27.00s.png`

- **Root Cause:** `EARS["right"]` is centered too high (`cz = 0.28`), leaving 782 right-ear skin triangles outside `ear_right` while capturing 374 dark hair triangles inside it, and `make_head_textures.py` skips dark specks on uncovered ear triangles and fails to clean sub-threshold (`lum <= 0.30`) dark flecks on the right helix rim.
- **Exact File & Line Numbers:**
  - `/python/workspace/meshy_handoff/tools/build_head_avatar.py`: lines `60–61` and `780–785`
- **Raw Code Replacement Block (`/python/workspace/meshy_handoff/tools/build_head_avatar.py:60-61`):**

```python
STUDS = {"left": (0.36, 0.01, 0.15), "right": (-0.31, 0.05, 0.17)}   # earring stud centres (measured)
EARS = {"left": ((0.35, 0.045, 0.175), (0.14, 0.18)), "right": ((-0.31, 0.040, 0.165), (0.15, 0.19))}  # centre, (ry, rz)
```

- **Raw Code Replacement Block (`/python/workspace/meshy_handoff/tools/build_head_avatar.py:780-785`):**

```python
def ear_mask(name):
    (cx, cy, cz), (ry, rz) = EARS[name]
    sgn = 1.0 if cx > 0 else -1.0
    return ((sgn * poly_centres[:, 0] > 0.24) & ((poly_centres[:, 1] - cy) ** 2 / ry ** 2
                                                 + (poly_centres[:, 2] - cz) ** 2 / rz ** 2 < 1.0)
            & ((kinds == KIND_ORIG) | (kinds == KIND_FILL)))
```

---

## BUG-4 — Isolated Dark Forehead / Inner-Left-Brow Blemish Dot & Ear Rim Flecks (`00:05.00`, `00:15.50`, `00:17.00`, `00:27.00`)
**Frames:** `annotated/02_00m05.00s_3q_forehead_dot_bang_jagged.png`, `annotated/04_00m15.50s_pucker_lower_lip_vertical_cleft.png`, `annotated/05_00m17.00s_open_mouth_lower_lip_pinch_forehead_dot.png`, `zooms/zoom_04_BUG4_forehead_brow_dot_15.50s.png`

- **Root Cause:** The skin-speck detector at `make_head_textures.py:471` excludes all of `face_zone`, allowing the isolated dark vertex cluster at `[0.129, -0.366, 0.310]` above the inner left brow to bypass inpainting, while `ear_skin` median filtering at line `514` fails to catch dark rim flecks classified as hair or sitting just outside `ear_zone`.
- **Exact File & Line Numbers:** `/python/workspace/meshy_handoff/tools/make_head_textures.py`: lines `469–518`
- **Raw Code Replacement Block:**

```python
# Skin specks (bright or dark single spots, e.g. on the neck, ears, and forehead glabella):
# skin texels deviating from the median of their 40 nearest skin neighbours by more than threshold.
sk = o & ~hair_now & ~face_zone & ~repaint
sk_i = np.flatnonzero(sk)
pool = sk_i[::3]
_, jj = cKDTree(pos[pool]).query(pos[sk_i], k=40)
med = np.median(base[pool][jj], axis=1)
speck = np.zeros(len(tt), bool)
dev = np.abs(base[sk_i] - med).max(1)
near_lobe = np.min(np.linalg.norm(pos[sk_i][:, None, :] - studs[None, :, :], axis=2), axis=1) < 0.06
speck[sk_i] = dev > np.where(near_lobe, 0.055, 0.095)
repaint |= speck
target_cls = np.where(speck, 0, target_cls)

# Isolated forehead/glabella dark blemish removal (captures stray dark spots like [0.129, -0.366, 0.310]
# inside face_zone without touching eyebrows, lashes, or hanging bangs).
eye_centres = np.array([e["centre"] for e in EYES])
brow_z_min = float(eye_centres[:, 2].max()) + 0.030
forehead_skin = o & face_zone & (pos[:, 2] > brow_z_min) & (pos[:, 1] > -0.395) & ~repaint
fh_dark = forehead_skin & (lum(base) < 0.34)
if fh_dark.any():
    fh_img = np.zeros((N, N), bool)
    fh_img[ys_[fh_dark], xs_[fh_dark]] = True
    fh_skin_img = np.zeros((N, N), bool)
    fh_skin_img[ys_[forehead_skin & ~fh_dark], xs_[forehead_skin & ~fh_dark]] = True
    lab_f, nlab_f = ndimage.label(fh_img, structure=np.ones((3, 3)))
    if nlab_f > 0:
        sizes_f = ndimage.sum(np.ones_like(lab_f), lab_f, index=np.arange(1, nlab_f + 1))
        blemish_img = np.zeros((N, N), bool)
        for li, sl in enumerate(ndimage.find_objects(lab_f), start=1):
            if sl is None or sizes_f[li - 1] > 180:
                continue
            y0, y1 = max(sl[0].start - 3, 0), min(sl[0].stop + 3, N)
            x0, x1 = max(sl[1].start - 3, 0), min(sl[1].stop + 3, N)
            blob = lab_f[y0:y1, x0:x1] == li
            ring = ndimage.binary_dilation(blob, iterations=2) & ~blob
            if ring.any() and fh_skin_img[y0:y1, x0:x1][ring].mean() > 0.80:
                blemish_img[y0:y1, x0:x1][blob] = True
        fh_blem = fh_dark & blemish_img[ys_, xs_]
        repaint |= fh_blem
        target_cls = np.where(fh_blem, 0, target_cls)
        log(f"forehead blemishes: {int(fh_blem.sum())} texels")

# Right/left ear helix dark flecks (including sub-threshold dark pinholes near outer ear rim)
ear_rim = o & (ear_zone | ((np.abs(pos[:, 0]) > 0.26) & (pos[:, 1] > -0.14) & (pos[:, 1] < 0.16) & (pos[:, 2] > -0.02) & (pos[:, 2] < 0.27)))
ear_fleck = ear_rim & ~repaint & (lum(base) < 0.30) & (frac_t < 0.35)
repaint |= ear_fleck
target_cls = np.where(ear_fleck, 0, target_cls)
log(f"skin specks: {int(speck.sum())} texels, ear rim flecks: {int(ear_fleck.sum())} texels")

# earring crust left on the lobes: grey / silver texels (desaturated, not dark hair) within 4.5 cm of the
# stud centres -> lobe skin
for c in studs:
    near = np.linalg.norm(pos - c, axis=1) < 0.045
    crust = near & o & (sat(base) < 0.30) & (lum(base) > 0.22) & ~hair_now
    repaint |= crust
    target_cls = np.where(crust, 0, target_cls)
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

# Ear skin: every skin texel on the ears takes the median of its 24 nearest clean ear-skin texels
# (lum > 0.30), and flattens residual normal-map folds on the ear helix/lobe.
ear_skin = o & ear_rim & ~is_hair_col(base)
clean = np.flatnonzero(ear_skin & (lum(base) > 0.30))[::2]
_, jj = cKDTree(pos[clean]).query(pos[ear_skin], k=24)
base[ear_skin] = np.median(base[clean][jj], axis=1)
nts[ear_skin] = nts[ear_skin] * 0.35 + np.array([0.0, 0.0, 0.65])
nts[ear_skin] /= np.linalg.norm(nts[ear_skin], axis=1, keepdims=True) + 1e-12
log(f"ear skin cleaned: {int(ear_skin.sum())} texels")
```

---

## BUG-5 — Left Earlobe Fill Notch & Right Ear Helix Fold (`107.7°` Dihedral Crease) (`00:10.00`, `00:25.00`, `00:27.00`)
**Frames:** `annotated/03_00m10.00s_left_profile_lip_bulge_lobe_notch_bangs.png`, `zooms/zoom_05_BUG5_left_earlobe_notch_and_bangs_10.00s.png`, `zooms/zoom_03_BUG3_right_ear_helix_specks_27.00s.png`

- **Root Cause:** `fill_faired()` clamps the raw stud-cut rim (`chain` + `out1`) as rigid boundary conditions, preserving sharp stud-collar tangents that fold the lobe fill into a `107.7°` diagonal notch missed by `fair_folds(limit=120.0)`.
- **Exact File & Line Numbers:** `/python/workspace/meshy_handoff/tools/build_head_avatar.py`: lines `306–341` and `393–416`
- **Raw Code Replacement Block (`/python/workspace/meshy_handoff/tools/build_head_avatar.py:306-341`):**

```python
def fill_faired(chain, kind=KIND_FILL):
    """Close a hole with concentric quad rings + a centre fan, solve biharmonic fairing,
    then run 4 Taubin passes over the patch and rim so scanned stud-collar creases vanish."""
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
    relax_zone = uset | cset
    for _ in range(4):
        for lam in (0.45, -0.47):
            new_co = {}
            for v in relax_zone:
                nb = [e.other_vert(v).co for e in v.link_edges]
                if not nb:
                    continue
                avg = sum(nb, Vector()) / len(nb)
                weight = 1.0 if v in uset else 0.55
                new_co[v] = v.co + (avg - v.co) * (lam * weight)
            for v, co_ in new_co.items():
                v.co = co_
    return faces
```

- **Raw Code Replacement Block (`/python/workspace/meshy_handoff/tools/build_head_avatar.py:393-416`):**

```python
def fair_folds(tag, limit=120.0, passes=8):
    """Taubin (lambda/mu) fairing around every edge whose faces fold back by more than `limit` degrees
    (plus a tighter 75 deg limit on ear skin/lobe fills to kill helix and lobe creases)."""
    def _ear_side(v):
        return abs(v.co.x) > 0.25 and -0.14 < v.co.y < 0.16 and -0.02 < v.co.z < 0.34

    for it in range(passes):
        bm.normal_update()
        bad = [
            e for e in bm.edges
            if len(e.link_faces) == 2 and dihedral_deg(e) > (75.0 if (_ear_side(e.verts[0]) or _ear_side(e.verts[1])) else limit)
        ]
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
        print(f"FOLDS {tag} pass {it}: {len(bad)} edges above threshold, faired {len(zone)} vertices")
    bm.normal_update()
    left = [e for e in bm.edges if len(e.link_faces) == 2 and dihedral_deg(e) > limit]
    print(f"FOLDS {tag}: {len(left)} edges above {limit:.0f} deg remain (strand blade tips)")
```

---

## BUG-6 — Glossy Plastic Specular Band on Neck & Pale Inner-Lip Rim Sheen (`00:02.00`, `00:25.00`, `00:27.00`, `00:30.00`)
**Frames:** `annotated/01_00m02.00s_front_mouth_open_lip_rim_collar.png`, `annotated/08_00m25.00s_right_ear_helix_specks_hairline_neck_gloss.png`, `annotated/09_00m27.00s_right_ear_dark_spots_crease_neck_sheen.png`, `zooms/zoom_06_BUG6_neck_plastic_sheen_27.00s.png`

- **Root Cause:** `make_head_textures.py:580` sets neck skin roughness to `0.56` and lip rim roughness to `0.30` while `meshy_model.frag:102` sends unattenuated `1.6`-radiance back-light GGX specular across the cylindrical neck, producing a bright vertical waxy reflection band and pale lip rim.
- **Exact File & Line Numbers:**
  - `/python/workspace/meshy_handoff/tools/make_head_textures.py`: lines `567–583`
  - `/python/workspace/shaders/meshy_model.frag`: lines `69–118`
- **Raw Code Replacement Block (`/python/workspace/meshy_handoff/tools/make_head_textures.py:567-583`):**

```python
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
lipw = sstep(0.014, 0.005, np.abs(pos[:, 2] - crease)) * sstep(HALF_W * 0.90, HALF_W * 0.50, np.abs(pos[:, 0] - X_MID)) \
    * (pos[:, 1] < -0.32)
glossy = np.maximum(glossy, 0.55 * lipw)                                                          # softer lip sheen (min ~0.42)
neck_ear = sstep(-0.04, -0.14, pos[:, 2]) | (np.abs(pos[:, 0]) > 0.25)
base_skin_r = np.where(neck_ear, 0.66, 0.58)
rough = np.where(skin_t, base_skin_r - 0.22 * glossy, rough)
rough = np.where(skin & hair_tex, 0.74, rough)
log(f"roughness: skin texels {int(skin_t.sum())} (min {rough[skin_t].min():.2f}, max {rough[skin_t].max():.2f}), "
    f"hair {int((skin & hair_tex).sum())} at 0.74")
```

- **Raw Code Replacement Block (`/python/workspace/shaders/meshy_model.frag:69-118`):**

```glsl
void main() {
    vec4 base = texture(baseColorMap, vUV) * f.baseColorFactor;
    vec4 mr = texture(metallicRoughnessMap, vUV);
    float roughness = clamp(mr.g * f.mrn.y, 0.04, 1.0);
    float metallic = clamp(mr.b * f.mrn.x, 0.0, 1.0);

    vec3 V = normalize(f.cameraPos.xyz - vWorld);
    vec3 N = normalize(vNormal);
    bool skinPath = (f.morphInfo.z & 1u) != 0u;
    float f0 = 0.04;
    if (skinPath) {
        if (!gl_FrontFacing) N = -N;
        f0 = uintBitsToFloat(f.morphInfo.w);
    } else if (dot(N, V) < 0.0) {
        N = -N;
    }
    N = perturbNormal(N);
    if (skinPath) {
        vec3 dndx = dFdx(N), dndy = dFdy(N);
        float variance = 0.25 * (dot(dndx, dndx) + dot(dndy, dndy));
        float kernel = min(2.0 * variance, 0.18);
        float a = roughness * roughness;
        roughness = sqrt(sqrt(clamp(a * a + kernel, 0.0, 1.0)));
    }

    float sss = clamp(f.emissiveFactor.w, 0.0, 1.0);
    float backRough = skinPath ? clamp(roughness + 0.14, 0.04, 1.0) : roughness;
    vec3 backRad = skinPath ? vec3(1.15) : vec3(1.6);
    vec3 c = vec3(0.0);
    c += shade(N, V, normalize(vec3(0.55, 0.65, 1.0)), vec3(3.2), base.rgb, metallic, roughness, sss, f0);
    c += shade(N, V, normalize(vec3(-0.9, 0.15, 0.55)), vec3(1.0), base.rgb, metallic, roughness, sss, f0);
    c += shade(N, V, normalize(vec3(0.1, 0.5, -1.0)), backRad, base.rgb, metallic, backRough, sss, f0);
    float ao = clamp(mr.r, 0.0, 1.0);
    c *= ao;
    float rim = pow(1.0 - max(dot(N, V), 0.0), 3.0);
    float rimAmount = 0.55 * ao * (sss > 0.0 ? 0.0 : 1.0);
    c += rim * vec3(0.45, 0.65, 0.95) * rimAmount;
    c += vec3(0.10) * base.rgb * ao;
    c += texture(emissiveMap, vUV).rgb * f.emissiveFactor.rgb;

    c = c / (c + vec3(1.0));
    c = pow(c, vec3(1.0 / 2.2));
    outColor = vec4(c, 1.0);
}
```
