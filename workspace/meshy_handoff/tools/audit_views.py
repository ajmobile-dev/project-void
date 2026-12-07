"""Render a GLB through the real Vulkan renderer at the 12 camera angles of the visual defect audit
(head/visual_defect_audit/fix-immediately.md) and write one PNG per view plus a contact sheet, and
macro crops (zoom_*.png, zooms.png) of the audit's zoom areas from 4x-size renders.

    python audit_views.py <model.glb> <out_dir> [scale]

scale multiplies the audit window size (576x639); default 2 (1152x1278) so defects are easy to see.
"""
import math
import os
import sys
import time

sys.path.insert(0, "/python/workspace")
from PySide6.QtCore import QRect, Qt                                   # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter   # noqa: E402

app = QGuiApplication(["audit", "-platform", "offscreen"])
import numpy as np                                                      # noqa: E402
from vulkan_meshy_renderer import MeshyModelRenderer                    # noqa: E402

glb, out_dir = sys.argv[1], sys.argv[2]
scale = float(sys.argv[3]) if len(sys.argv) > 3 else 2.0
os.makedirs(out_dir, exist_ok=True)
W, H = int(576 * scale), int(639 * scale)
d = math.radians
VIEWS = [   # (name, yaw, pitch): yaw 0 = front; positive yaw turns the face toward the viewer's left
    ("01_back", d(180), 0.0),
    ("02_right_rear", d(135), 0.0),
    ("03_right_side", d(110), 0.0),
    ("04_right_profile", d(90), 0.0),
    ("05_right_ear_close", d(100), d(-8)),
    ("06_tilted_neck_collar", d(150), d(25)),
    ("07_left_rear", d(-135), 0.0),
    ("08_left_profile", d(-90), 0.0),
    ("09_left_3q", d(-55), 0.0),
    ("10_front_3q", d(-25), 0.0),
    ("11_front", 0.0, 0.0),
    ("12_crown_top_rear", d(160), d(-40)),
]

m = MeshyModelRenderer(glb)
t0 = time.time()
while not m._ready and not m.failed and time.time() - t0 < 180:
    m.render(W, H)
    time.sleep(0.05)
assert m._ready, "renderer failed"
imgs, ms = [], []
for name, yaw, pitch in VIEWS:
    t = time.time()
    img = m.render(W, H, {"morphs": {}, "yaw": yaw, "pitch": pitch})
    ms.append((time.time() - t) * 1000)
    bg = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
    bg.fill(QColor(14, 14, 16))
    p = QPainter(bg)
    p.drawImage(0, 0, img)
    p.end()
    bg.save(os.path.join(out_dir, name + ".png"))
    imgs.append((name, bg))
# Macro crops: (name, yaw, pitch, centre in Blender coords (x, y, z), crop half-size in world units)
ZOOMS = [
    ("zoom_01_right_ear", d(90), 0.0, (-0.31, 0.03, 0.20), 0.16),
    ("zoom_02_left_ear", d(-90), 0.0, (0.35, 0.00, 0.20), 0.16),
    ("zoom_03_hair_back", d(150), 0.0, (-0.10, 0.25, 0.45), 0.25),
    ("zoom_04_bangs_forehead", d(-55), 0.0, (0.08, -0.40, 0.45), 0.25),
    ("zoom_05_eyes_nose_lips", 0.0, 0.0, (0.02, -0.40, 0.12), 0.24),
    ("zoom_06_nape_collar", d(150), d(25), (0.0, 0.15, -0.20), 0.25),
]
from vulkan_meshy_renderer import FIT_MARGIN, FOV_Y, euler_matrix     # noqa: E402
ZW, ZH = W * 2, H * 2
model = m._model


def project(p_blender, yaw, pitch):
    x, y, z = p_blender
    p = np.array([x, z, -y, 1.0])
    p = model.joints[0] @ p if model.skin_joints else model.model @ p
    lo, hi = model.bounds_min, model.bounds_max
    centre = (lo + hi) / 2.0
    half = (hi - lo) / 2.0 * FIT_MARGIN
    aspect, t = ZW / ZH, math.tan(FOV_Y / 2.0)
    dist = max(half[1] / t, half[0] / (t * aspect)) + half[2]
    q = euler_matrix(pitch, yaw, 0.0)[:3, :3] @ (p[:3] - centre) + centre
    rel = q - (centre + np.array([0.0, 0.0, dist]))
    px = ((rel[0] / -rel[2]) / (t * aspect) * 0.5 + 0.5) * ZW
    py = (0.5 - (rel[1] / -rel[2]) / t * 0.5) * ZH
    return px, py, ZH / (2 * t * -rel[2])          # pixels per world unit at that depth


zooms = []
for name, yaw, pitch, c, half_w in ZOOMS:
    img = m.render(ZW, ZH, {"morphs": {}, "yaw": yaw, "pitch": pitch})
    px, py, ppu = project(c, yaw, pitch)
    s = int(half_w * ppu)
    bg = QImage(ZW, ZH, QImage.Format.Format_ARGB32_Premultiplied)
    bg.fill(QColor(14, 14, 16))
    p = QPainter(bg)
    p.drawImage(0, 0, img)
    p.end()
    crop = bg.copy(QRect(int(px - s), int(py - s), 2 * s, 2 * s)).scaled(
        600, 600, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    crop.save(os.path.join(out_dir, name + ".png"))
    zooms.append((name, crop))
m.close()
zs = QImage(3 * 600, 2 * 622, QImage.Format.Format_ARGB32_Premultiplied)
zs.fill(QColor(236, 238, 242))
p = QPainter(zs)
p.setFont(QFont("Noto Sans", 9))
for k, (name, img) in enumerate(zooms):
    x, y = (k % 3) * 600, (k // 3) * 622
    p.drawImage(x, y + 22, img)
    p.setPen(QColor(20, 20, 20))
    p.drawText(QRect(x + 6, y + 2, 588, 20), Qt.AlignmentFlag.AlignVCenter, name)
p.end()
zs.save(os.path.join(out_dir, "zooms.png"))

cols, tw = 4, 432
th = int(tw * H / W) + 22
sheet = QImage(cols * tw, 3 * th, QImage.Format.Format_ARGB32_Premultiplied)
sheet.fill(QColor(236, 238, 242))
p = QPainter(sheet)
p.setFont(QFont("Noto Sans", 9))
for k, (name, img) in enumerate(imgs):
    x, y = (k % cols) * tw, (k // cols) * th
    p.drawImage(QRect(x, y + 22, tw, th - 22), img.scaled(tw, th - 22, Qt.AspectRatioMode.IgnoreAspectRatio,
                                                           Qt.TransformationMode.SmoothTransformation))
    p.setPen(QColor(20, 20, 20))
    p.drawText(QRect(x + 6, y + 2, tw - 12, 20), Qt.AlignmentFlag.AlignVCenter, name)
p.end()
sheet.save(os.path.join(out_dir, "sheet.png"))
print(f"AUDIT {len(imgs)} views {W}x{H}, frame ms mean {np.mean(ms):.1f} max {max(ms):.1f} -> {out_dir}")
