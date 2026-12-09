"""Per-model face calibration that the user edits in the viewer (the GLB is never changed).

profile: <model>.profile.json next to the GLB (or in $FACEKIT_PROFILES). Auto-detected values first, then corrected by hand (in the viewer or
         by editing the JSON). Keys (all optional; missing ones take DEFAULTS):
           eyes    the eye-opening curves, a few control points per curve (upper and lower, per eye); they
                   start from the feature detection (features.py); dragging a point rebuilds that eye's blink
           gaze    {"yaw": rad, "pitch": rad}: how far the eyes may turn
           limits  {channel: [lo, hi]}: channel range overrides
           gain    {channel: k}: channel strength (e.g. a jaw that opens too far on this model)
           map     {channel: {morph name: weight}}: rigged GLBs, which of the model's own morph targets a
                   channel drives (overrides the built-in name matching)
           head    {"neck_share": 0..1}: rigged GLBs with Neck and Head bones, the neck's share of a turn
edits:   triangles removed with the lasso (made degenerate in memory), in the order they were removed,
         so they can be undone. Saved to <model>.edits.json, beside the profile.
"""
import json
import os

import numpy as np
from scipy.interpolate import PchipInterpolator

PROFILES = os.environ.get("FACEKIT_PROFILES")   # one folder for all profiles; unset: next to each GLB
POINTS = 7              # control points per curve
DENSE = 109             # samples per curve handed to the rig


def _path(model, kind):
    folder = PROFILES or os.path.dirname(os.path.abspath(model))
    return os.path.join(folder, f"{os.path.basename(model)}.{kind}.json")


def from_features(feats):
    """Control points sampled from the detected curves: {"R"|"L": {"top": [[x, y]...], "bottom": [...]}}."""
    out = {}
    for tag, e in zip(("R", "L"), feats["eyes"]):
        lx = np.array(e["lid_x"])
        xs = np.linspace(lx.min(), lx.max(), POINTS)
        out[tag] = {k: np.c_[xs, np.interp(xs, lx, np.array(e[key]))].tolist()
                    for k, key in (("top", "lid_top"), ("bottom", "lid_bottom"))}
    return out


DEFAULTS = {"gaze": {"yaw": 0.35, "pitch": 0.25}, "limits": {}, "gain": {}, "map": {}, "head": {"neck_share": 0.4}}


def load(model):
    """The whole profile, DEFAULTS filled in -> (profile, saved?). "eyes" is None until detected or saved."""
    prof = json.loads(json.dumps(DEFAULTS))
    prof["eyes"] = None
    p = _path(model, "profile")
    if not os.path.exists(p):
        return prof, False
    with open(p) as f:
        d = json.load(f)
    for k, v in d.items():
        if isinstance(v, dict) and isinstance(prof.get(k), dict):
            prof[k].update(v)
        else:
            prof[k] = v
    return prof, True


def save(model, prof):
    os.makedirs(os.path.dirname(_path(model, "profile")), exist_ok=True)
    out = {"source": os.path.basename(model), "version": 2}
    out.update({k: v for k, v in prof.items() if k not in ("source", "version")})
    with open(_path(model, "profile"), "w") as f:
        json.dump(out, f, indent=1)


def load_profile(model, feats):
    """Eye curves only -> (curves, saved?): the saved ones, else from the detection."""
    prof, _ = load(model)
    if prof.get("eyes"):
        return prof["eyes"], True
    return from_features(feats), False


def save_profile(model, curves):
    """Save the eye curves, keeping the rest of the profile."""
    prof, _ = load(model)
    prof["eyes"] = curves
    save(model, prof)


def reset_profile(model):
    """Drop the saved eye curves (the rest of the profile stays)."""
    prof, saved = load(model)
    if not saved:
        return
    prof["eyes"] = None
    if any(prof[k] != v for k, v in DEFAULTS.items()):
        save(model, prof)
    else:
        os.remove(_path(model, "profile"))


def dense(pts, xs):
    pts = np.array(sorted(pts, key=lambda p: p[0]))
    x, y = pts[:, 0], pts[:, 1]
    keep = np.r_[True, np.diff(x) > 1e-6]
    f = PchipInterpolator(x[keep], y[keep], extrapolate=False)
    v = f(np.clip(xs, x[keep][0], x[keep][-1]))
    return v


def apply(feats, curves, surface_z=None):
    """Write the curves into the feature dict's eyes (lid_x, lid_top, lid_bottom, outline) in place."""
    for tag, e in zip(("R", "L"), feats["eyes"]):
        c = curves[tag]
        top, bot = np.array(c["top"]), np.array(c["bottom"])
        x0 = min(top[:, 0].min(), bot[:, 0].min())
        x1 = max(top[:, 0].max(), bot[:, 0].max())
        lx = np.linspace(x0, x1, DENSE)
        yt, yb = dense(top, lx), dense(bot, lx)
        # past one curve's end the opening closes on the other curve's end point
        yt = np.where(np.isnan(yt), np.interp(lx, bot[:, 0], bot[:, 1]), yt)
        yb = np.where(np.isnan(yb), np.interp(lx, top[:, 0], top[:, 1]), yb)
        e["lid_x"], e["lid_top"], e["lid_bottom"] = lx.tolist(), np.maximum(yt, yb).tolist(), np.minimum(yt, yb).tolist()
        if surface_z is not None:
            ring = np.r_[np.c_[lx, e["lid_top"]], np.c_[lx[::-1], e["lid_bottom"][::-1]]]
            e["outline"] = np.c_[ring, surface_z(ring)].tolist()
    return feats


def load_edits(model):
    p = _path(model, "edits")
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)["removed"]
    return []


def save_edits(model, removed):
    os.makedirs(os.path.dirname(_path(model, "profile")), exist_ok=True)
    with open(_path(model, "edits"), "w") as f:
        json.dump({"source": os.path.basename(model), "version": 1, "removed": removed}, f)
