"""Vulkan view of one GLB with face controls and measurement overlays. The GLB is never changed.

Usage: python raw_view.py [model.glb] [--shots <dir> [--only eyes|mouth]]
  default model: $FACEKIT_MODEL, else /python/glb_models/smooth_head_onyx_black.glb
  --shots <dir>: render a set of check images (no window needed) and exit

The head is a facekit.Face (/python/custom_libs/facekit): the dashboard's Vulkan renderer with the face built in memory and
driven by named channels. This viewer adds the measurement overlays, the control panel and the edit tools.
Mouse: drag rotates, wheel zooms.  Keys: space auto-spin, B blink, R reset view, Esc quit.
Edit panel: drag the eye-curve points (the blink is rebuilt on release; saved to <model>.profile.json next to the GLB),
or draw a lasso to remove a section (undo; saved to <model>.edits.json). Both are viewer-only.
"""
import math
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QApplication, QCheckBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

from facekit import Face, features as face_features, profile as face_profile
from facekit.view import FaceView

DEFAULT = os.environ.get("FACEKIT_MODEL", "/python/glb_models/smooth_head_onyx_black.glb")
SPIN = 0.5                  # rad/s auto-spin

LABELS = {"blink_L": "Blink left", "blink_R": "Blink right", "jaw": "Jaw open", "lips_part": "Lips part",
          "smile_L": "Smile left", "smile_R": "Smile right", "frown_L": "Frown left", "frown_R": "Frown right",
          "pucker": "Pucker", "brow_up_L": "Brow up left", "brow_up_R": "Brow up right", "brow_down": "Brows down"}
GROUPS = [("Eyes", ["blink_L", "blink_R"]),        # face channels (facekit.channels)
          ("Mouth", ["jaw", "lips_part", "smile_L", "smile_R", "frown_L", "frown_R", "pucker"]),
          ("Brows", ["brow_up_L", "brow_up_R", "brow_down"])]
OVERLAYS = [("grid", "Grid lines", False), ("balls", "Eyeball centres", True), ("axis", "Eye horizontal axis", True),
            ("gaze", "Gaze (iris + ray)", True), ("openings", "Eye openings", True), ("seam", "Lip seam", True)]


class Overlay:
    """Head-space points -> screen points, following the morphs and hiding what faces away."""

    def __init__(self, r):
        self.r = r
        f = r.feats
        self.eyes = [dict(c=np.array(e["centre"]), R=e["radius"], outline=np.array(e["outline"])) for e in f["eyes"]]
        seam = np.array(f["seam"])
        # two lines that meet at rest: the upper and lower lip edges (they part when the mouth opens)
        self.seams = [seam + [0, 0.004, 0], seam - [0, 0.008, 0]]
        self.nearest = {}

    def follow(self, pts, weights):
        key = id(pts)
        if key not in self.nearest:
            self.nearest[key] = self.r.tree.query(pts)[1]
        vi = self.nearest[key]
        out = pts.copy()
        for t, name in enumerate(self.r.names):
            wgt = weights.get(name, 0.0)
            if wgt:
                out += wgt * self.r.pos_deltas.gather(t, vi)
        return out, vi

    def project(self, pts, cam, size):
        view, proj, model_rot, _ = cam
        w, h = size
        hp = np.c_[pts, np.ones(len(pts))] @ (proj @ view @ model_rot).T
        ndc = hp[:, :3] / hp[:, 3:4]
        return np.c_[(ndc[:, 0] + 1) * 0.5 * w, (ndc[:, 1] + 1) * 0.5 * h]

    def facing(self, vi, cam):
        _, _, model_rot, eye = cam
        n = self.r.normals[vi] @ model_rot[:3, :3].T
        p = (np.c_[self.r.tree.data[vi], np.ones(len(vi))] @ model_rot.T)[:, :3]
        return np.einsum("ij,ij->i", n, eye - p) > 0


def _poly(painter, xy, closed=False, visible=None):
    """Polyline split where points are hidden."""
    run = []
    for i, p in enumerate(xy):
        if visible is None or visible[i]:
            run.append(QPointF(*p))
        elif run:
            painter.drawPolyline(QPolygonF(run)) if len(run) > 1 else None
            run = []
    if closed and run and (visible is None or visible[0]):
        run.append(QPointF(*xy[0]))
    if len(run) > 1:
        painter.drawPolyline(QPolygonF(run))


class View(FaceView):
    """FaceView plus the measurement overlays and the edit tools (eye curves, lasso)."""

    def __init__(self, path):
        super().__init__(Face(path))
        self.ov = None
        self.spin = False
        self.show = {k: on for k, _, on in OVERLAYS}
        self.edit = None                          # None, "curves" or "lasso"
        self.grab = None                          # (eye tag, "top"/"bottom", point index) while dragging
        self.lasso = []                           # screen points of the lasso being drawn
        self.status = None                        # callback(text) for the panel
        self.dirty = True                         # overlays changed: repaint without a new frame
        self.setMinimumSize(500, 500)

    @property
    def r(self):
        return self.face.r

    # the camera orbit and zoom live on the face
    yaw = property(lambda s: s.face.view_yaw, lambda s, v: setattr(s.face, "view_yaw", v))
    pitch = property(lambda s: s.face.view_pitch, lambda s, v: setattr(s.face, "view_pitch", v))
    zoom = property(lambda s: s.face.zoom, lambda s, v: setattr(s.face, "zoom", v))
    lid_band = property(lambda s: s.face.lid_band, lambda s, v: setattr(s.face, "lid_band", v))

    @property
    def on_change(self):
        return self.on_view_change

    @on_change.setter
    def on_change(self, fn):
        self.on_view_change = fn

    def before_frame(self, now, dt):
        if self.spin and self._drag is None:
            self.yaw = (self.yaw + SPIN * dt) % (2 * math.pi)
            if self.on_change:
                self.on_change()

    def frame_ready(self):
        if self.ov is None and self.r.feats is not None and self.r.rig_error is None and self.r.pos_deltas is not None:
            self.ov = Overlay(self.r)
        self.dirty = False

    def tick(self):
        super().tick()
        if self.dirty:                            # overlay-only change (lasso stroke, handle, toggles)
            self.dirty = False
            self.update()

    def paint_extra(self, p):
        if self.ov is not None and self.face.last_pose is not None:
            self.draw_overlays(p, (self.width(), self.height()))

    def draw_overlays(self, p, size):
        ov, sh = self.ov, self.show
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cam = self._cam(size)
        weights = self.face.last_pose["morphs"]
        if sh["grid"]:
            lo, hi = np.array(self.r.feats["bounds"][0]), np.array(self.r.feats["bounds"][1])
            zf = hi[2]
            for v in np.arange(-1.0, 1.0001, 0.1):
                major = abs(v) < 1e-6
                p.setPen(QPen(QColor(255, 255, 255, 140 if major else 55), 1.4 if major else 1))
                if lo[0] - 1e-6 <= v <= hi[0] + 1e-6:
                    line = np.array([[v, lo[1], zf], [v, hi[1], zf]])
                    _poly(p, ov.project(line, cam, size))
                if lo[1] - 1e-6 <= v <= hi[1] + 1e-6:
                    line = np.array([[lo[0], v, zf], [hi[0], v, zf]])
                    _poly(p, ov.project(line, cam, size))
        if sh["openings"]:
            p.setPen(QPen(QColor(0, 220, 255), 1.6))
            for e in ov.eyes:
                pts, vi = ov.follow(e["outline"], weights)
                _poly(p, ov.project(pts, cam, size), closed=True, visible=ov.facing(vi, cam))
        if sh["seam"]:
            p.setPen(QPen(QColor(60, 255, 90), 1.8))
            for line in ov.seams:
                pts, vi = ov.follow(line, weights)
                _poly(p, ov.project(pts, cam, size), visible=ov.facing(vi, cam))
        if self.edit == "curves":
            self.draw_curves(p, cam, size)
        if self.edit == "lasso" and len(self.lasso) > 1:
            p.setPen(QPen(QColor(255, 80, 200), 1.6, Qt.PenStyle.DashLine))
            _poly(p, np.array(self.lasso), closed=True)
        centres = np.array([e["c"] for e in ov.eyes])
        if sh["axis"]:
            d = centres[1] - centres[0]
            ends = np.array([centres[0] - 0.35 * d, centres[1] + 0.35 * d])
            p.setPen(QPen(QColor(255, 70, 70), 1.4, Qt.PenStyle.DashLine))
            _poly(p, ov.project(ends, cam, size))
            p.setPen(QPen(QColor(255, 70, 70), 1.4))
            for e in ov.eyes:     # each eye's own horizontal axis, one radius either side
                _poly(p, ov.project(np.array([e["c"] - [e["R"], 0, 0], e["c"] + [e["R"], 0, 0]]), cam, size))
        if sh["gaze"]:
            gy, gp = self.r.gaze["R"]
            dirn = np.array([math.sin(gy) * math.cos(gp), math.sin(gp), math.cos(gy) * math.cos(gp)])
            a = np.cross(dirn, [0, 1, 0]); a /= np.linalg.norm(a)
            b = np.cross(a, dirn)
            for e in ov.eyes:
                for frac, col in ((0.40, QColor(80, 170, 255)), (0.15, QColor(255, 255, 255))):
                    ang = np.linspace(0, 2 * math.pi, 33)
                    ring = e["c"] + e["R"] * (math.cos(frac) * dirn + math.sin(frac) *
                                              (np.cos(ang)[:, None] * a + np.sin(ang)[:, None] * b))
                    p.setPen(QPen(col, 1.6))
                    _poly(p, ov.project(ring, cam, size))
                p.setPen(QPen(QColor(80, 170, 255, 170), 1.2, Qt.PenStyle.DotLine))
                _poly(p, ov.project(np.array([e["c"], e["c"] + dirn * 0.45]), cam, size))
        if sh["balls"]:
            xy = ov.project(centres, cam, size)
            p.setPen(QPen(QColor(255, 210, 0), 1.2))
            p.setBrush(QColor(255, 40, 40))
            font = QFont(); font.setPointSize(8); p.setFont(font)
            for (x, y), e in zip(xy, ov.eyes):
                p.drawEllipse(QPointF(x, y), 4, 4)
                p.drawText(QPointF(x + 7, y - 6), "({:+.3f}, {:+.3f}, {:+.3f})  R {:.3f}".format(*e["c"], e["R"]))
            p.setBrush(Qt.BrushStyle.NoBrush)

    # ---- eye curves
    def _handles(self):
        """[(tag, which, i, xyz)] for every control point."""
        out = []
        for tag, c in self.r.curves.items():
            for which in ("top", "bottom"):
                pts = np.array(c[which])
                z = self.r.surface_z(pts)
                for i, (x, y) in enumerate(pts):
                    out.append((tag, which, i, np.array([x, y, z[i]])))
        return out

    def draw_curves(self, p, cam, size):
        ov = self.ov
        for tag, c in self.r.curves.items():
            for which, col in (("top", QColor(255, 170, 0)), ("bottom", QColor(120, 255, 120))):
                pts = np.array(c[which])
                xs = np.linspace(pts[:, 0].min(), pts[:, 0].max(), 60)
                ys = face_profile.dense(pts, xs)
                line = np.c_[xs, ys, self.r.surface_z(np.c_[xs, ys]) + 0.001]
                p.setPen(QPen(col, 1.8))
                _poly(p, ov.project(line, cam, size))
        for tag, which, i, xyz in self._handles():
            (sx, sy), = ov.project(xyz[None, :] + [0, 0, 0.001], cam, size)
            on = self.grab is not None and self.grab[:3] == (tag, which, i)
            p.setPen(QPen(QColor(255, 255, 255), 1.4))
            p.setBrush(QColor(255, 60, 60) if on else (QColor(255, 170, 0) if which == "top" else QColor(120, 255, 120)))
            p.drawEllipse(QPointF(sx, sy), 5, 5)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _cam(self, size=None):
        """The camera of the frame on screen (view orbit + head turn, as the renderer got them)."""
        w, h = size or (self.width(), self.height())
        lp = self.face.last_pose or {"yaw": self.yaw, "pitch": self.pitch}
        return self.r.camera(w, h, lp["yaw"], lp["pitch"])

    def _pick(self, pos):
        cam, size = self._cam(), (self.width(), self.height())
        best = None
        for tag, which, i, xyz in self._handles():
            (sx, sy), = self.ov.project(xyz[None, :], cam, size)
            d = math.hypot(sx - pos.x(), sy - pos.y())
            if d < 10 and (best is None or d < best[0]):
                best = (d, (tag, which, i, xyz))
        return best[1] if best else None

    def _move_handle(self, pos):
        """Screen move -> model (x, y) move through the local projection Jacobian at the handle."""
        tag, which, i, xyz = self.grab
        cam, size = self._cam(), (self.width(), self.height())
        e = 1e-3
        p0, px, py = self.ov.project(np.array([xyz, xyz + [e, 0, 0], xyz + [0, e, 0]]), cam, size)
        J = np.c_[(px - p0) / e, (py - p0) / e]
        d = np.linalg.lstsq(J, np.array([pos.x(), pos.y()]) - p0, rcond=None)[0]
        nx, ny = xyz[0] + d[0], xyz[1] + d[1]
        pts = self.r.curves[tag][which]
        # keep the points in x order
        lo = pts[i - 1][0] + 0.002 if i > 0 else -1e9
        hi = pts[i + 1][0] - 0.002 if i < len(pts) - 1 else 1e9
        pts[i] = [float(np.clip(nx, lo, hi)), float(ny)]
        z = float(self.r.surface_z(np.array([pts[i]]))[0])
        self.grab = (tag, which, i, np.array([pts[i][0], pts[i][1], z]))
        self.dirty = True

    def _say(self, text):
        if self.status:
            self.status(text)

    def _finish_curve(self):
        tag = self.grab[0]
        self.grab = None
        self._say(f"rebuilding blink {tag}...")
        QApplication.processEvents()
        try:
            self.r.rebuild_blink(tag)
            face_profile.save_profile(self.r.path, self.r.curves)
            self.ov = Overlay(self.r)
            self._say(f"blink {tag} rebuilt; curves saved")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self._say(f"rebuild failed: {exc!r}")
        self.dirty = True

    def reset_curves(self):
        face_profile.reset_profile(self.r.path)
        self.r.curves = face_profile.from_features(face_features.load(self.r.path))
        self.face.profile["eyes"] = None
        for tag in ("R", "L"):
            self.r.rebuild_blink(tag)
        self.ov = Overlay(self.r)
        self._say("curves reset to the detection")
        self.dirty = True

    # ---- lasso
    def _finish_lasso(self):
        poly = np.array(self.lasso)
        self.lasso = []
        if len(poly) < 3:
            return
        from matplotlib.path import Path
        r = self.r
        cam, size = self._cam(), (self.width(), self.height())
        _, _, model_rot, eye = cam
        tris = r.ia_orig
        Pc = r.Pa[tris].mean(1)
        live = r.ia[:, 0] != r.ia[:, 1]
        xy = self.ov.project(Pc, cam, size)
        inside = Path(poly).contains_points(xy) & live
        # only triangles facing the camera (the far side of the head is never taken)
        fn = np.cross(r.Pa[tris[:, 1]] - r.Pa[tris[:, 0]], r.Pa[tris[:, 2]] - r.Pa[tris[:, 0]])
        fn_w = fn @ model_rot[:3, :3].T
        pw = (np.c_[Pc, np.ones(len(Pc))] @ model_rot.T)[:, :3]
        inside &= np.einsum("ij,ij->i", fn_w, eye - pw) > 0
        ids = np.nonzero(inside)[0]
        if not len(ids):
            self._say("lasso: nothing selected")
            return
        r.set_removed(r.removed + [ids.tolist()])
        face_profile.save_edits(r.path, r.removed)
        self._say(f"lasso: {len(ids)} triangles removed ({len(r.removed)} edits; saved)")
        self.dirty = True

    def undo_lasso(self):
        if self.r.removed:
            self.r.set_removed(self.r.removed[:-1])
            face_profile.save_edits(self.r.path, self.r.removed)
            self._say(f"undone; {len(self.r.removed)} lasso edits left")
            self.dirty = True

    def clear_lasso(self):
        self.r.set_removed([])
        face_profile.save_edits(self.r.path, [])
        self._say("all lasso edits cleared")
        self.dirty = True

    # ---- input
    def mousePressEvent(self, e):
        if self.ov is not None and self.edit == "curves" and e.button() == Qt.MouseButton.LeftButton:
            self.grab = self._pick(e.position())
            if self.grab is not None:
                self.dirty = True
                return
        if self.ov is not None and self.edit == "lasso" and e.button() == Qt.MouseButton.LeftButton:
            self.lasso = [(e.position().x(), e.position().y())]
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.grab is not None:
            self._move_handle(e.position())
            return
        if self.lasso:
            self.lasso.append((e.position().x(), e.position().y()))
            self.dirty = True
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.grab is not None:
            self._finish_curve()
        elif self.lasso:
            self._finish_lasso()
        super().mouseReleaseEvent(e)


class Panel(QWidget):
    def __init__(self, view: View):
        super().__init__()
        self.v = view
        lay = QVBoxLayout(self)
        self.sliders = {}

        def slider(grid, row, label, lo, hi, val, cb, fmt="{:.2f}", scale=100.0):
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(int(lo * scale), int(hi * scale))
            s.setValue(int(val * scale))
            num = QLabel(fmt.format(val))
            num.setMinimumWidth(44)

            def changed(i):
                num.setText(fmt.format(i / scale))
                cb(i / scale)
                self.v.dirty = True
            s.valueChanged.connect(changed)
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(s, row, 1)
            grid.addWidget(num, row, 2)
            return s

        g = QGroupBox("Overlays")
        gl = QVBoxLayout(g)
        for key, label, on in OVERLAYS:
            cb = QCheckBox(label)
            cb.setChecked(on)
            cb.toggled.connect(lambda val, k=key: (self.v.show.__setitem__(k, val), setattr(self.v, "dirty", True)))
            gl.addWidget(cb)
        lay.addWidget(g)

        g = QGroupBox("Head and camera")
        gg = QGridLayout(g)
        self.sliders["yaw"] = slider(gg, 0, "Turn", -180, 180, 0, lambda v: setattr(self.v, "yaw", math.radians(v)),
                                     "{:.0f}°", 1)
        self.sliders["pitch"] = slider(gg, 1, "Tilt", -60, 60, 0, lambda v: setattr(self.v, "pitch", math.radians(v)),
                                       "{:.0f}°", 1)
        self.sliders["zoom"] = slider(gg, 2, "Zoom", 1, 8, 1, lambda v: setattr(self.v, "zoom", v), "{:.2f}x")
        spin = QCheckBox("Auto-spin")
        spin.toggled.connect(lambda val: setattr(self.v, "spin", val))
        wire = QCheckBox("Wireframe")
        wire.toggled.connect(lambda val: (setattr(self.v, "wire", val), setattr(self.v, "dirty", True)))
        self.sliders["head_roll"] = slider(gg, 3, "Head roll", -23, 23, 0,
                                           lambda v: self.v.face.set("head_roll", math.radians(v)), "{:.0f}°", 1)
        gg.addWidget(spin, 4, 0)
        gg.addWidget(wire, 4, 1)
        self.spin_box = spin
        lay.addWidget(g)

        g = QGroupBox("Gaze")
        gg = QGridLayout(g)
        gl_ = self.v.face.profile["gaze"]
        self.sliders["gaze_yaw"] = slider(gg, 0, "Look left/right", -round(math.degrees(gl_["yaw"])),
                                          round(math.degrees(gl_["yaw"])), 0,
                                          lambda v: self.v.face.set("gaze_yaw", math.radians(v)), "{:.0f}°", 1)
        self.sliders["gaze_pitch"] = slider(gg, 1, "Look up/down", -round(math.degrees(gl_["pitch"])),
                                            round(math.degrees(gl_["pitch"])), 0,
                                            lambda v: self.v.face.set("gaze_pitch", math.radians(v)), "{:.0f}°", 1)
        lay.addWidget(g)

        for title, names in GROUPS:
            g = QGroupBox(title)
            gg = QGridLayout(g)
            for i, n in enumerate(names):
                self.sliders[n] = slider(gg, i, LABELS[n], 0, 1, 0, lambda v, n=n: self.v.face.set(n, v))
            if title == "Eyes":
                b = QPushButton("Blink now")
                b.clicked.connect(self.blink)
                gg.addWidget(b, len(names), 0, 1, 3)
                cb = QCheckBox("Lid band (original paint)")
                cb.toggled.connect(lambda val: (setattr(self.v, "lid_band", val), setattr(self.v, "dirty", True)))
                gg.addWidget(cb, len(names) + 1, 0, 1, 3)
            lay.addWidget(g)

        g = QGroupBox("Edit (viewer only; the GLB is never changed)")
        gg = QGridLayout(g)
        self.edit_curves = QCheckBox("Edit eye curves (drag the points)")
        self.edit_lasso = QCheckBox("Lasso remove (draw round a section)")
        self.edit_curves.toggled.connect(lambda val: self.set_edit("curves", val))
        self.edit_lasso.toggled.connect(lambda val: self.set_edit("lasso", val))
        gg.addWidget(self.edit_curves, 0, 0, 1, 2)
        gg.addWidget(self.edit_lasso, 1, 0, 1, 2)
        for col, (text, fn) in enumerate((("Reset curves", lambda: self.v.reset_curves()),
                                          ("Undo lasso", lambda: self.v.undo_lasso()))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            gg.addWidget(b, 2, col)
        b = QPushButton("Clear all lasso edits")
        b.clicked.connect(lambda: self.v.clear_lasso())
        gg.addWidget(b, 3, 0, 1, 2)
        self.status = QLabel("Right-drag or drag off the points still turns the head.")
        self.status.setWordWrap(True)
        gg.addWidget(self.status, 4, 0, 1, 2)
        view.status = self.status.setText
        lay.addWidget(g)

        row = QHBoxLayout()
        b = QPushButton("Reset face")
        b.clicked.connect(self.reset_face)
        row.addWidget(b)
        b = QPushButton("Reset view")
        b.clicked.connect(self.reset_view)
        row.addWidget(b)
        lay.addLayout(row)
        lay.addStretch(1)
        view.on_change = self.sync_view

    def blink(self):
        self.v.face.blink()

    def set_edit(self, mode, on):
        other = self.edit_lasso if mode == "curves" else self.edit_curves
        if on:
            other.blockSignals(True)
            other.setChecked(False)
            other.blockSignals(False)
            self.v.edit = mode
        elif self.v.edit == mode:
            self.v.edit = None
        self.v.grab, self.v.lasso = None, []
        self.v.dirty = True

    def reset_face(self):
        for n in [n for _, names in GROUPS for n in names] + ["gaze_yaw", "gaze_pitch", "head_roll"]:
            self.sliders[n].setValue(0)

    def reset_view(self):
        self.spin_box.setChecked(False)
        for n in ("yaw", "pitch"):
            self.sliders[n].setValue(0)
        self.sliders["zoom"].setValue(100)
        self.v.yaw = self.v.pitch = 0.0
        self.v.zoom = 1.0
        self.v.dirty = True

    def sync_view(self):
        """Keep the Turn / Tilt / Zoom sliders in step with mouse drags, wheel and auto-spin."""
        for key, val in (("yaw", math.degrees((self.v.yaw + math.pi) % (2 * math.pi) - math.pi)),
                         ("pitch", math.degrees(self.v.pitch)), ("zoom", self.v.zoom * 100)):
            s = self.sliders[key]
            s.blockSignals(True)
            s.setValue(int(round(val)))
            s.blockSignals(False)


class Window(QWidget):
    def __init__(self, path):
        super().__init__()
        self.setWindowTitle(f"Face view - {os.path.basename(path)}")
        self.view = View(path)
        panel = Panel(self.view)
        scroll = QScrollArea()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(360)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.view, 1)
        lay.addWidget(scroll)
        self.panel = panel
        self.resize(1300, 950)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Escape:
            self.close()
        elif k == Qt.Key.Key_Space:
            self.panel.spin_box.toggle()
        elif k == Qt.Key.Key_B:
            self.panel.blink()
        elif k == Qt.Key.Key_R:
            self.panel.reset_view()

    def closeEvent(self, e):
        self.view.timer.stop()
        self.view.r.close()
        super().closeEvent(e)


def f_channels():
    from facekit import CHANNELS
    return CHANNELS


def shots(path, out, only=None):
    """Render check images: neutral, each motion at full strength, two angles with overlays, the staged
    mouth and eye close-ups. only="eyes" or "mouth" renders just that set."""
    os.makedirs(out, exist_ok=True)
    v = View(path)
    v.resize(800, 800)
    t0 = time.time()
    while (v.img is None or v.ov is None) and time.time() - t0 < 300 and not v.face.failed:
        v.dirty = True
        v.tick()
        QApplication.processEvents()
        time.sleep(0.05)
    if v.ov is None:
        print("failed:", v.r.failed, v.r.rig_error)
        return

    def save(name, zoom=2.4, **kw):
        f = v.face
        f.set_many({n: rest for n, (_, _, rest) in f_channels().items()})
        f.set_many(kw.get("morphs", {}))
        v.yaw, v.pitch, v.zoom = kw.get("yaw", 0.0), kw.get("pitch", 0.0), zoom
        f.set_many(dict(zip(("gaze_yaw", "gaze_pitch"), kw.get("gaze", [0.0, 0.0]))))
        v.show = {k: kw.get("overlays", False) for k, _, _ in OVERLAYS}
        v.dirty = True
        v.tick()
        img = QImage(v.size(), QImage.Format.Format_ARGB32)
        v.render(img)
        img.save(os.path.join(out, name + ".png"))
    if only != "eyes":
        general(save)
    if only in (None, "mouth"):
        mouth_shots(v, save, out)
    if only in (None, "eyes"):
        eye_shots(v, save, out)
    print("shots in", out)


def eye_shots(v, save, out):
    """Both eyes, front and 3/4, at blink 0 / 0.5 / 1.0, cropped around the eyes; plus the open eyes with the
    original lid paint for comparison."""
    v.resize(1600, 1600)
    eyes = v.r.feats["eyes"]
    mid = (np.array(eyes[0]["centre"]) + np.array(eyes[1]["centre"])) / 2 + [0.0, 0.0, 0.08]
    for band in (False, True):
        for a in ((0.0, 0.5, 1.0) if not band else (0.0,)):
            for view, yaw in (("front", 0.0), ("3q", 0.6)):
                name = f"eyes_{view}_{int(a * 100):03d}" + ("_band" if band else "")
                v.lid_band = band
                zoom = 2.6 if yaw == 0 else 2.2
                save(name, zoom=zoom, yaw=yaw, morphs={"blink_L": a, "blink_R": a})
                cam = v.r.camera(1600, 1600, yaw, 0.0)
                cx, cy = v.ov.project(mid[None, :], cam, (1600, 1600))[0]
                x0 = int(np.clip(cx - 600, 0, 400))
                img = QImage(os.path.join(out, name + ".png"))
                img.copy(x0, int(cy) - 170, 1200, 340).save(os.path.join(out, name + ".png"))
    v.lid_band = False


def mouth_shots(v, save, out):
    """The staged mouth: front, 3/4 and both profiles, cropped around the mouth (the camera has no pan)."""
    v.resize(1400, 1400)
    mid = np.array(v.r.feats["seam"])[len(v.r.feats["seam"]) // 2][None, :] + [0.0, -0.03, -0.02]
    for a in (0.3, 0.6, 1.0):
        for view, yaw in (("front", 0.0), ("3q", 0.6), ("profL", math.pi / 2), ("profR", -math.pi / 2)):
            name = f"mouth_{view}_{int(a * 100):03d}"
            save(name, zoom=1.8, yaw=yaw, pitch=-0.1, morphs={"jaw": a})
            cam = v.r.camera(1400, 1400, yaw, -0.1)
            cx, cy = v.ov.project(v.ov.follow(mid, v.face.last_pose["morphs"])[0], cam, (1400, 1400))[0]
            img = QImage(os.path.join(out, name + ".png"))
            img.copy(int(cx) - 260, int(cy) - 260, 520, 520).scaled(780, 780).save(os.path.join(out, name + ".png"))


def general(save):
    save("neutral_overlays", overlays=True, gaze=[0.3, 0.15])
    save("threequarter_overlays", zoom=1.6, yaw=0.6, overlays=True)
    save("neutral")
    for n in [n for _, names in GROUPS for n in names]:
        save(n, morphs={n: 1.0})
    save("jaw_overlays", morphs={"jaw": 1.0}, overlays=True)


if __name__ == "__main__":
    args = sys.argv[1:]
    out = only = None
    if "--shots" in args:
        out = args[args.index("--shots") + 1]
        del args[args.index("--shots"):args.index("--shots") + 2]
    if "--only" in args:
        only = args[args.index("--only") + 1]
        del args[args.index("--only"):args.index("--only") + 2]
    model = os.path.abspath(args[0] if args else DEFAULT)
    app = QApplication(sys.argv)
    if out:
        shots(model, out, only)
        sys.exit(0)
    w = Window(model)
    w.show()
    sys.exit(app.exec())
