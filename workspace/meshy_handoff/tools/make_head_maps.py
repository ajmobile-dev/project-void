"""Eye maps for the human head avatar (rendering-instructions.md: cyan eye glow).

    python make_head_maps.py <head.glb> <out_dir>

Writes:
  <out_dir>/emissive.png   2048x2048 RGB: neon cyan glow on the iris pixels (pupil stays dark), black
                           elsewhere. The glow is limited to the eye openings so blue hair streaks
                           never glow.
  <out_dir>/eyes.json      per eye: centre (Blender coords: +Z up, face -Y) and opening radii.

Texture-space gaze was tried and dropped: this asset's UV atlas splits each eye area into many small
islands, so the UV Jacobian is inconsistent between eyes and an iris shift would tear.
"""
import io
import json
import struct
import sys

import numpy as np
from PIL import Image

GLOW_RGB = np.array([0.0, 0.78, 1.0])      # between #00A6FF and #00E5FF
MAP_SIZE = 2048
OPEN_RX, OPEN_RZ = 0.070, 0.026             # eye opening half-size (world units), measured on the render
EYE_Z_BAND = (0.22, 0.33)

glb_path, out_dir = sys.argv[1], sys.argv[2]
data = open(glb_path, "rb").read()
jlen = struct.unpack_from("<I", data, 12)[0]
gltf = json.loads(data[20:20 + jlen])
BIN = 20 + jlen + 8
COMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
DT = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}


def read(i):
    a = gltf["accessors"][i]
    v = gltf["bufferViews"][a["bufferView"]]
    n, dt = COMP[a["type"]], DT[a["componentType"]]
    start = BIN + v.get("byteOffset", 0) + a.get("byteOffset", 0)
    return np.frombuffer(data, dt, count=a["count"] * n, offset=start).reshape(a["count"], n)


prim = gltf["meshes"][0]["primitives"][0]
pos_g = read(prim["attributes"]["POSITION"]).astype(np.float64)
uv = read(prim["attributes"]["TEXCOORD_0"]).astype(np.float64)
tris = read(prim["indices"]).reshape(-1, 3)
# glTF (+Y up, face +Z) -> Blender (+Z up, face -Y)
pos = np.stack([pos_g[:, 0], -pos_g[:, 2], pos_g[:, 1]], axis=1)

mat = gltf["materials"][prim.get("material", 0)]
img_i = gltf["textures"][mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]]["source"]
view = gltf["bufferViews"][gltf["images"][img_i]["bufferView"]]
base = np.asarray(Image.open(io.BytesIO(data[BIN + view.get("byteOffset", 0):BIN + view.get("byteOffset", 0) + view["byteLength"]])).convert("RGB"), np.float32) / 255
H, W = base.shape[:2]


def sample(img, u, v):
    h, w = img.shape[:2]
    return img[np.clip((v * h).astype(int), 0, h - 1), np.clip((u * w).astype(int), 0, w - 1)]   # glTF: v=0 is the top row


def iris_like(rgb):
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    return (b > 0.45) & (b > r + 0.18) & (b > g + 0.05)


# 1. Iris vertices: blue in the base color, at eye height, on the front of the face.
vcol = sample(base, uv[:, 0], uv[:, 1])
cand = np.flatnonzero(iris_like(vcol) & (pos[:, 2] > EYE_Z_BAND[0]) & (pos[:, 2] < EYE_Z_BAND[1]) & (pos[:, 1] < -0.30) & (pos[:, 1] > -0.355))   # eye surface; bangs hang further forward
assert len(cand) >= 6, f"only {len(cand)} iris vertices found"
split = (pos[cand, 0].min() + pos[cand, 0].max()) / 2
eyes = []
for name, sel in (("right", cand[pos[cand, 0] < split]), ("left", cand[pos[cand, 0] >= split])):
    # character's right eye is at -X (the face looks toward -Y)
    c = pos[sel].mean(axis=0)
    # vertices in the opening ellipse around the iris
    d = np.hypot((pos[:, 0] - c[0]) / OPEN_RX, (pos[:, 2] - c[2]) / OPEN_RZ)
    region = np.flatnonzero((d < 1.6) & (pos[:, 1] < c[1] + 0.05))
    eyes.append({"name": name, "centre": c.round(5).tolist(), "radii": [OPEN_RX, OPEN_RZ],
                 "iris_vertices": int(len(sel))})
    print(f"EYE {name}: centre {c.round(3)}, {len(sel)} iris verts")

# 2. Rasterise the eye-opening mask into UV space (barycentric per-vertex weights); limits the glow.
weight = np.zeros(len(pos))
for e in eyes:
    c = np.array(e["centre"])
    d = np.hypot((pos[:, 0] - c[0]) / OPEN_RX, (pos[:, 2] - c[2]) / OPEN_RZ)
    weight = np.maximum(weight, np.clip(1.25 - d, 0.0, 1.0) * (pos[:, 1] < c[1] + 0.05))
mask = np.zeros((MAP_SIZE, MAP_SIZE), np.float32)
for t in tris[weight[tris].max(axis=1) > 0]:
    p = np.column_stack([uv[t, 0] * MAP_SIZE, uv[t, 1] * MAP_SIZE])
    x0, y0 = np.floor(p.min(0)).astype(int)
    x1, y1 = np.ceil(p.max(0)).astype(int)
    if x1 - x0 > 200 or y1 - y0 > 200:          # skip triangles straddling a UV seam
        continue
    xs, ys = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
    (ax, ay), (bx, by), (cx, cy) = p
    den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
    if abs(den) < 1e-12:
        continue
    l1 = ((by - cy) * (xs - cx) + (cx - bx) * (ys - cy)) / den
    l2 = ((cy - ay) * (xs - cx) + (ax - cx) * (ys - cy)) / den
    l3 = 1 - l1 - l2
    inside = (l1 >= -1e-3) & (l2 >= -1e-3) & (l3 >= -1e-3)
    val = l1 * weight[t[0]] + l2 * weight[t[1]] + l3 * weight[t[2]]
    yy, xx = ys[inside].astype(int), xs[inside].astype(int)
    ok = (yy >= 0) & (yy < MAP_SIZE) & (xx >= 0) & (xx < MAP_SIZE)
    mask[yy[ok], xx[ok]] = np.maximum(mask[yy[ok], xx[ok]], val[inside][ok])

# 3. Glow: iris-coloured pixels inside the eye openings.
small = np.asarray(Image.fromarray((base * 255).astype(np.uint8)).resize((MAP_SIZE, MAP_SIZE), Image.LANCZOS), np.float32) / 255
r, g, b = small[..., 0], small[..., 1], small[..., 2]
iris = np.clip((b - np.maximum(r, g) - 0.05) / 0.25, 0, 1) * np.clip((b - 0.30) / 0.3, 0, 1) * (mask > 0.2)
glow = (GLOW_RGB[None, None, :] * iris[..., None]).astype(np.float32)
Image.fromarray((glow * 255 + 0.5).astype(np.uint8), "RGB").save(f"{out_dir}/emissive.png", optimize=True)
json.dump({"eyes": eyes, "map_size": MAP_SIZE}, open(f"{out_dir}/eyes.json", "w"), indent=1)
print(f"MAPS glow texels {int((iris > 0.5).sum())}, mask texels {int((mask > 0.5).sum())}")
