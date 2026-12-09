"""python -m facekit [model.glb] [--check DIR]

Without --check: a FaceView window with automatic blinks and the eyes looking around now and then.
--check DIR: render check images of the Face API (channels, visemes, gaze, roll, animate, blink and the
dashboard pose dict) for the model, print what it supports, and exit.
"""
import math
import os
import random
import sys
import time

from PySide6.QtWidgets import QApplication

from facekit import Face

DEFAULT = os.environ.get("FACEKIT_MODEL", "/python/glb_models/smooth_head_onyx_black.glb")


def _wait(face, w, h, limit=600):
    t0 = time.time()
    while time.time() - t0 < limit and not face.failed:
        img = face.render(w, h)
        if img is not None:
            return img
        time.sleep(0.05)
    return None


def _crop(img, zoom_box):
    if zoom_box is None:
        return img
    x, y, w, h = zoom_box
    W, H = img.width(), img.height()
    return img.copy(int(x * W), int(y * H), int(w * W), int(h * H))


def _gaze_shift(face, yaw):
    """How far the front of the right eyeball moves (model units) when the eye turns by yaw: the joint
    matrix applied to the point on the ball straight ahead of its centre."""
    import numpy as np
    r = face.r
    c = r.eye_centres["R"]
    R = 0.089
    front = np.r_[c + [0, 0, R], 1.0]
    r.gaze = {"R": (yaw, 0.0), "L": (yaw, 0.0)}
    j = r._model.posed_joints({}, np.eye(4))
    moved = np.linalg.inv(j[0]) @ j[1] @ front
    return float(np.linalg.norm(moved[:3] - front[:3]))


def check(path, out, size=900):
    os.makedirs(out, exist_ok=True)
    tag = os.path.splitext(os.path.basename(path))[0]
    face = Face(path)
    t0 = time.time()
    if _wait(face, size, size) is None:
        print("failed to load", path)
        return False
    print(f"{tag}: {face.kind} head, ready in {time.time() - t0:.0f}s")
    print("  supports:", " ".join(c for c in face.supported() if not c.startswith("viseme_")), "+ 14 visemes")
    rest = {n: r for n, (_, _, r) in __import__("facekit").CHANNELS.items()}
    raw = face.kind == "raw"
    face_box = (0.28, 0.18, 0.44, 0.50) if raw else None      # raw onyx head: crop to the face
    face.zoom = 1.0

    def shot(name, values=None, pose=None, zoom=1.6, view=(0.0, 0.0), box=face_box, after=None, mode="textured"):
        face.set_many(rest)
        face.set_many(values or {})
        face.view_yaw, face.view_pitch = view
        face.zoom = zoom
        if after:
            after()
        img = None
        for _ in range(3):              # render() returns None when nothing changed: force with a size nudge
            img = face.render(size, size, pose, mode=mode) or img
            if img is not None:
                break
            face.render(size + 2, size)
        _crop(img, box).save(os.path.join(out, f"{tag}_{name}.png"))

    shot("neutral")
    eye_box = (0.28, 0.29, 0.44, 0.12) if raw else None
    for name, vals in (("gaze_left", {"gaze_yaw": 0.35}), ("gaze_right", {"gaze_yaw": -0.35}),
                       ("gaze_up", {"gaze_pitch": 0.25})):
        shot(name, vals, box=eye_box)
        if raw:                         # the onyx eyeballs have no iris: the wireframe shows them turn
            shot(name + "_wire", vals, box=eye_box, mode="wire")
    if raw:
        shot("gaze_ahead_wire", {}, box=eye_box, mode="wire")
        print(f"  gaze: {face.r.eye_verts} eyeball verts on 2 eye joints; "
              f"turn at 0.35 rad moves the iris centre {_gaze_shift(face, 0.35) * 1000:.1f} mm")
    shot("roll", {"head_roll": 0.3}, zoom=1.0, box=None)
    shot("turn", {"head_yaw": 0.5, "head_pitch": 0.2}, zoom=1.0, box=None)
    for v in ("AA", "OO", "EE", "MBP"):
        shot(f"viseme_{v}", {f"viseme_{v}": 1.0})
    shot("smile_brows", {"smile": 0.8, "brow_up": 0.7})
    # animate: jaw to 1 over 0.6 s, captured part way
    face.set_many(rest)
    face.animate("jaw", 1.0, 0.6)
    time.sleep(0.3)
    face.update()
    mid = face.get("jaw")
    shot("animate_jaw_mid", {}, after=lambda: face.set("jaw", mid))
    print(f"  animate: jaw at {mid:.2f} after 0.3 of 0.6 s")
    face.set_many(rest)
    face.blink()
    time.sleep(0.09)                     # inside the hold
    shot("blink_call", {}, after=lambda: None)
    time.sleep(0.3)                      # let the blink finish
    # look_at a point up and to the model's left
    face.set_many(rest)
    face.look_at((0.6, 0.6, 2.0))
    face.update()
    print(f"  look_at: gaze yaw {face.get('gaze_yaw'):.2f} pitch {face.get('gaze_pitch'):.2f}")
    # the dashboard's pose dict (ARKit names, Neck/Head bones), as its animator sends it
    pose = {"bones": {"Neck": (0.0, 0.12, 0.04), "Head": (0.05, 0.18, 0.06)},
            "morphs": {"jawOpen": 0.45, "eyeBlinkLeft": 1.0, "eyeBlinkRight": 0.0, "mouthClose": 0.0},
            "yaw": 0.0, "pitch": 0.0}
    shot("dashboard_pose", pose=pose, zoom=1.0, box=None)
    lp = face.last_pose
    print("  dashboard pose ->", {k: round(v, 2) for k, v in lp["morphs"].items() if abs(v) > 1e-3},
          "bones", {k: tuple(round(a, 2) for a in v) for k, v in lp["bones"].items()},
          "yaw", round(lp["yaw"], 2), "roll", round(face.r.roll, 2))
    # timing: frames per second at the dashboard's usual size
    n, t1 = 0, time.time()
    while time.time() - t1 < 3.0:
        face.set("jaw", 0.5 + 0.5 * math.sin(n * 0.3))
        face.render(720, 900)
        n += 1
    print(f"  {n / (time.time() - t1):.1f} frames/s at 720x900 (jaw moving)")
    face.close()
    return True


def window(path):
    from facekit.view import FaceView
    v = FaceView(Face(path, auto_blink=True))
    v.setWindowTitle(f"facekit - {os.path.basename(path)}")
    nxt = [time.monotonic() + 2.0]

    def wander(now, dt):
        if now > nxt[0]:
            v.face.look_at((random.uniform(-0.3, 0.3), random.uniform(-0.15, 0.15)), seconds=0.25)
            nxt[0] = now + random.uniform(1.5, 4.0)
    v.before_frame = wander
    v.resize(900, 1000)
    v.show()
    return v


if __name__ == "__main__":
    args = sys.argv[1:]
    out = None
    if "--check" in args:
        out = args[args.index("--check") + 1]
        del args[args.index("--check"):args.index("--check") + 2]
    app = QApplication(sys.argv)
    paths = [os.path.abspath(a) for a in args] or [os.path.abspath(DEFAULT)]
    if out:
        ok = all([check(p, out) for p in paths])
        sys.exit(0 if ok else 1)
    w = window(paths[0])
    sys.exit(app.exec())
