"""Build an emissive texture from the cyan light pixels in the remeshed GLB's base color map.

Usage: python make_emissive.py <remesh.glb> <out_dir>
Writes <out_dir>/emissive.png (sRGB, same size as base color) and <out_dir>/emissive_preview.png.
"""
import io
import json
import struct
import sys

import numpy as np
from PIL import Image, ImageFilter

glb_path, out_dir = sys.argv[1], sys.argv[2]
data = open(glb_path, "rb").read()
json_len = struct.unpack_from("<I", data, 12)[0]
gltf = json.loads(data[20:20 + json_len])
bin_start = 20 + json_len + 8

material = gltf["materials"][0]
tex_index = material["pbrMetallicRoughness"]["baseColorTexture"]["index"]
image = gltf["images"][gltf["textures"][tex_index]["source"]]
view = gltf["bufferViews"][image["bufferView"]]
start = bin_start + view.get("byteOffset", 0)
base = Image.open(io.BytesIO(data[start:start + view["byteLength"]])).convert("RGB")
print("base color", base.size)

rgb = np.asarray(base, dtype=np.float32) / 255.0
hsv = np.asarray(base.convert("HSV"), dtype=np.float32) / 255.0
hue = hsv[..., 0] * 360.0
sat, val = hsv[..., 1], hsv[..., 2]


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


# Cyan / light-blue lights: hue 165..215 degrees, clearly saturated and not dark.
hue_mask = smoothstep(160, 172, hue) * (1.0 - smoothstep(208, 220, hue))
mask = hue_mask * smoothstep(0.35, 0.55, sat) * smoothstep(0.30, 0.50, val)

# Soften the edge by a pixel so the glow does not alias at texel boundaries.
mask_img = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.0))
mask = np.asarray(mask_img, dtype=np.float32) / 255.0

emissive = rgb * mask[..., None]
Image.fromarray((emissive * 255 + 0.5).astype(np.uint8)).save(f"{out_dir}/emissive.png", optimize=True)

lit = mask > 0.5
print(f"emissive texels: {lit.sum()} ({100.0 * lit.mean():.3f}% of the map)")
preview = Image.fromarray(np.concatenate([(rgb * 255).astype(np.uint8), (emissive * 255).astype(np.uint8)], 1))
preview.resize((1600, 800)).save(f"{out_dir}/emissive_preview.png")
