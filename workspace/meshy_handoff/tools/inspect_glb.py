"""Print the skin, morph targets and material of a GLB (no dependencies beyond numpy).

Usage: python inspect_glb.py <file.glb>
"""
import json
import struct
import sys

import numpy as np

data = open(sys.argv[1], "rb").read()
json_len = struct.unpack_from("<I", data, 12)[0]
gltf = json.loads(data[20:20 + json_len])
BIN = 20 + json_len + 8
COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
DTYPES = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}


def view_array(view_index, offset, dtype, count, ncomp):
    view = gltf["bufferViews"][view_index]
    start = BIN + view.get("byteOffset", 0) + offset
    size = np.dtype(dtype).itemsize * ncomp
    stride = view.get("byteStride") or size
    raw = np.frombuffer(data, np.uint8, count=stride * (count - 1) + size, offset=start)
    rows = np.lib.stride_tricks.as_strided(raw, (count, size), (stride, 1))
    return rows.copy().view(dtype).reshape(count, ncomp)


def read(accessor_index):
    acc = gltf["accessors"][accessor_index]
    ncomp, dtype, count = COMPONENTS[acc["type"]], DTYPES[acc["componentType"]], acc["count"]
    if "bufferView" in acc:
        out = view_array(acc["bufferView"], acc.get("byteOffset", 0), dtype, count, ncomp).astype(np.float64)
    else:
        out = np.zeros((count, ncomp))
    sparse = acc.get("sparse")
    if sparse:
        idx = sparse["indices"]
        ids = view_array(idx["bufferView"], idx.get("byteOffset", 0), DTYPES[idx["componentType"]], sparse["count"], 1)[:, 0]
        val = sparse["values"]
        out[ids.astype(int)] = view_array(val["bufferView"], val.get("byteOffset", 0), dtype, sparse["count"], ncomp)
    if acc.get("normalized"):
        out /= np.iinfo(dtype).max
    return out


print("nodes:")
for i, node in enumerate(gltf["nodes"]):
    print(f"  {i} {node.get('name')} children={node.get('children')} mesh={node.get('mesh')} skin={node.get('skin')} "
          f"T={[round(t, 3) for t in node.get('translation', [])]} R={[round(r, 3) for r in node.get('rotation', [])]}")
for skin in gltf.get("skins", []):
    names = [gltf["nodes"][j]["name"] for j in skin["joints"]]
    print("skin joints (index order):", names)
mesh = gltf["meshes"][0]
names = mesh.get("extras", {}).get("targetNames", [])
print("default morph weights:", mesh.get("weights"))
for prim in mesh["primitives"]:
    attrs = prim["attributes"]
    print("attributes:", sorted(attrs), "| verts", gltf["accessors"][attrs["POSITION"]]["count"],
          "| tris", gltf["accessors"][prim["indices"]]["count"] // 3,
          "| index componentType", gltf["accessors"][prim["indices"]]["componentType"])
    if "WEIGHTS_0" in attrs:
        w = read(attrs["WEIGHTS_0"])
        j = read(attrs["JOINTS_0"]).astype(int)
        print(f"skin weight sums: min {w.sum(1).min():.4f} max {w.sum(1).max():.4f}; "
              f"vertices per dominant joint: {np.bincount(j[np.arange(len(j)), w.argmax(1)], minlength=3).tolist()}")
    for name, target in zip(names, prim.get("targets", [])):
        d = np.linalg.norm(read(target["POSITION"]), axis=1)
        print(f"  target {name:14s} moved {int((d > 1e-5).sum()):5d} verts, max delta {d.max():.4f}, normals {'NORMAL' in target}")
print("material:", json.dumps(gltf["materials"][0]))
