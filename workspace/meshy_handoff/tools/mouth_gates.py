"""Mouth hotfix acceptance renders (head/mouth_seam_stills/instruction.md Section 4), through the real
Vulkan renderer (vulkan_meshy_renderer.py), cropped on the mouth.

    python mouth_gates.py <avatar_core.glb> <out.png>

Poses go through the same mouthClose <= jawOpen clamp as the runtime animator (meshy_animation.py),
because a raw mouthClose with the jaw shut is the ARKit corrective the solver never produces.
"""
import math
import sys
import time

sys.path.insert(0, "/python/workspace")
from PySide6.QtCore import QRect, Qt                                   # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter   # noqa: E402

app = QGuiApplication(["gates", "-platform", "offscreen"])
import numpy as np                                                      # noqa: E402
from vulkan_meshy_renderer import FOV_Y, FIT_MARGIN, MeshyModelRenderer, euler_matrix   # noqa: E402

glb, out_png = sys.argv[1], sys.argv[2]
MOUTH_BLENDER = (0.023, -0.375, -0.018)      # measured mouth centre (Blender: x, y, z)
W, H = 1100, 1180
D35, D55 = math.radians(35), math.radians(55)
GATES = [
    ("G1 neutral front", {}, 0.0),
    ("G1 neutral 3/4 +35", {}, D35),
    ("G1 neutral 3/4 -35", {}, -D35),
    ("G2 jawOpen 0.55", {"jawOpen": 0.55}, 0.0),
    ("G2 jawOpen 1.0", {"jawOpen": 1.0}, 0.0),
    ("G3 pucker .9 + jaw .2", {"mouthPucker": 0.9, "jawOpen": 0.2}, 0.0),
    ("G3 funnel .9 + jaw .4", {"mouthFunnel": 0.9, "jawOpen": 0.4}, 0.0),
    ("G4 jaw .8, +35", {"jawOpen": 0.8}, D35),
    ("G4 jaw .8, -35", {"jawOpen": 0.8}, -D35),
    ("G4 jaw .8, +55", {"jawOpen": 0.8}, D55),
    ("G4 jaw .8, -55", {"jawOpen": 0.8}, -D55),
    ("G5 close 1 / jaw 0 (clamped)", {"mouthClose": 1.0, "jawOpen": 0.0}, 0.0),
    ("G5 close 1 / jaw .5 (clamped)", {"mouthClose": 1.0, "jawOpen": 0.5}, 0.0),
    ("G5 close .5 / jaw .5, 3/4", {"mouthClose": 0.5, "jawOpen": 0.5}, D35),
    ("G6 jaw .35", {"jawOpen": 0.35}, 0.0),
    ("G6 jaw .85", {"jawOpen": 0.85}, 0.0),
    ("G6 smile .8", {"mouthSmile": 0.8}, 0.0),
    ("G6 jaw .85 side", {"jawOpen": 0.85}, math.radians(80)),
]

m = MeshyModelRenderer(glb)
t0 = time.time()
while not m._ready and not m.failed and time.time() - t0 < 120:
    m.render(W, H)
    time.sleep(0.05)
assert m._ready, "renderer failed"
model = m._model


def project(p_gltf, yaw):
    """Pixel position of a glTF-space point, using the renderer's camera."""
    lo, hi = model.bounds_min, model.bounds_max
    centre = (lo + hi) / 2.0
    half = (hi - lo) / 2.0 * FIT_MARGIN
    aspect, t = W / H, math.tan(FOV_Y / 2.0)
    dist = max(half[1] / t, half[0] / (t * aspect)) + half[2]
    rot = euler_matrix(0.0, yaw, 0.0)
    q = rot[:3, :3] @ (np.asarray(p_gltf) - centre) + centre
    eye = centre + np.array([0.0, 0.0, dist])
    rel = q - eye
    x_ndc = (rel[0] / -rel[2]) / (t * aspect)
    y_ndc = (rel[1] / -rel[2]) / t
    return (x_ndc * 0.5 + 0.5) * W, (0.5 - y_ndc * 0.5) * H


bx, by, bz = MOUTH_BLENDER
mouth_gltf = (bx, bz, -by)
tiles, frame_ms = [], []
for label, morphs, yaw in GATES:
    morphs = dict(morphs)
    if "mouthClose" in morphs:                                         # runtime clamp (bug-fixes 7.1)
        morphs["mouthClose"] = min(morphs["mouthClose"], morphs.get("jawOpen", 0.0))
    t = time.time()
    img = m.render(W, H, {"morphs": morphs, "yaw": yaw})
    frame_ms.append((time.time() - t) * 1000)
    cx, cy = project(mouth_gltf, yaw)
    size = 360
    tile = img.copy(QRect(int(cx - size / 2), int(cy - size * 0.42), size, int(size * 0.84)))
    tiles.append((label, tile))
m.close()

cols, tw, th = 3, 360, int(360 * 0.84) + 26
sheet = QImage(cols * tw, -(-len(tiles) // cols) * th, QImage.Format.Format_ARGB32_Premultiplied)
sheet.fill(QColor(236, 238, 242))
p = QPainter(sheet)
p.setFont(QFont("Noto Sans", 9))
for k, (label, tile) in enumerate(tiles):
    x, y = (k % cols) * tw, (k // cols) * th
    p.fillRect(x, y + 22, tw, th - 22, QColor(20, 26, 41))
    p.drawImage(x, y + 22, tile)
    p.setPen(QColor(20, 20, 20))
    p.drawText(QRect(x + 6, y + 2, tw - 12, 20), Qt.AlignmentFlag.AlignVCenter, label)
p.end()
sheet.save(out_png)
print(f"GATES {len(tiles)} renders, frame time mean {np.mean(frame_ms):.1f} ms, max {max(frame_ms):.1f} ms -> {out_png}")
