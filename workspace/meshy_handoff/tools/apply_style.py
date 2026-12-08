"""Stylesheets for the human head: recolour the finished texture maps per region, mesh untouched.

    python apply_style.py --record <rig_dir> <styles_dir/default.json>
    python apply_style.py <style.json> <rig_dir> <out_dir>

The texture stage (make_head_textures.py) builds the cleaned default maps into <rig_dir>/avatar_core.glb
and saves the regions in <rig_dir>/style_regions.npz (label per texel + soft weights, gutter-filled like the maps). --record
measures the default look into default.json: per-region colours, roughness, metallic, emissive, plus a
digest of the mesh / rig / morph bytes. A style lists the same regions; every region whose entry equals
default.json is left exactly as it is (so default.json reproduces the default maps byte for byte), the
others are recoloured per texel:

  skin, lip     colour: target colour x (luminance / default luminance)^contrast, plus a share of the
                original hue variation (skin micro-variation is kept); roughness: default range mapped
                linearly onto the style's range (the gloss pattern is kept)
  hair, brow,   tone: luminance mapped onto a dark -> light gradient (the strand pattern is kept);
  lash          roughness / metallic follow the strand brightness inside the style's ranges
  iris          colour as skin, optional angular facets; emissive colour replaced, strength kept
  sclera        roughness
Painted hair blends into the skin through the saved hair weight, so the hairline root shadow takes the
hair tone instead of staying a dark rim. Each map that no region changes keeps its original PNG bytes.

The output is <out_dir>/avatar_core.glb (a copy of the rig's GLB with the four images replaced) and
<out_dir>/textures/*.png. The mesh, UVs, rig and morphs are never touched; the run refuses a GLB whose
geometry digest differs from the one recorded in default.json.
"""
import hashlib
import io
import json
import os
import shutil
import struct
import sys

import numpy as np
from PIL import Image

MAPS = ("base_color", "metallic_roughness", "normal", "emissive")
L_SKIN, L_CAV, L_TEETH, L_CAP, L_IRIS, L_SCLERA = 1, 2, 3, 4, 5, 6
LUM = np.array([0.2126, 0.7152, 0.0722], np.float32)
REGIONS = ("skin", "lip", "hair", "brow", "lash", "iris", "sclera")


# ------------------------------------------------------------------------------- GLB
def read_glb(path):
    data = open(path, "rb").read()
    jl = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20:20 + jl])
    b0 = 20 + jl + 8
    blen = struct.unpack_from("<I", data, 20 + jl)[0]
    return gltf, data[b0:b0 + blen]


def write_glb(path, gltf, binc, replace):
    """Rewrite the GLB with image bytes replaced (by image name); bufferViews re-laid out, 4-byte aligned
    (same layout rule as make_head_textures.write_glb)."""
    views = gltf["bufferViews"]
    img_view = {gltf["images"][i]["bufferView"]: gltf["images"][i]["name"] for i in range(len(gltf["images"]))}
    out = bytearray()
    for vi, v in enumerate(views):
        o = v.get("byteOffset", 0)
        chunk = replace[img_view[vi]] if vi in img_view else binc[o:o + v["byteLength"]]
        while len(out) % 4:
            out.append(0)
        v["byteOffset"] = len(out)
        v["byteLength"] = len(chunk)
        out += chunk
    while len(out) % 4:
        out.append(0)
    gltf["buffers"][0]["byteLength"] = len(out)
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(out)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, total))
        fh.write(struct.pack("<I4s", len(js), b"JSON") + js)
        fh.write(struct.pack("<I4s", len(out), b"BIN\0") + bytes(out))


def geometry_digest(gltf, binc):
    """sha256 over every bufferView that is not an image, plus the JSON of meshes, accessors, skins,
    nodes and animations: anything that would change the shape, UVs, rig or morphs changes this."""
    img_views = {im["bufferView"] for im in gltf["images"]}
    h = hashlib.sha256()
    for vi, v in enumerate(gltf["bufferViews"]):
        if vi in img_views:
            continue
        o = v.get("byteOffset", 0)
        h.update(binc[o:o + v["byteLength"]])
    for key in ("meshes", "accessors", "skins", "nodes", "animations"):
        h.update(json.dumps(gltf.get(key), sort_keys=True).encode())
    return h.hexdigest()


# ------------------------------------------------------------------------------- maps
def load_maps(rig_dir):
    """The four maps as embedded in <rig_dir>/avatar_core.glb (by image name), so only the GLB and
    style_regions.npz are needed; returns the PNG bytes and float images."""
    gltf, binc = read_glb(os.path.join(rig_dir, "avatar_core.glb"))
    raw = {}
    for im in gltf["images"]:
        v = gltf["bufferViews"][im["bufferView"]]
        o = v.get("byteOffset", 0)
        raw[im["name"]] = binc[o:o + v["byteLength"]]
    assert set(raw) == set(MAPS), f"GLB images {set(raw)} != {set(MAPS)}"
    img = {}
    for m in ("base_color", "metallic_roughness", "emissive"):
        img[m] = np.asarray(Image.open(io.BytesIO(raw[m])).convert("RGB")).astype(np.float32) / 255.0
    return raw, img


def load_regions(rig_dir):
    z = np.load(os.path.join(rig_dir, "style_regions.npz"))
    return {k: (z[k] if k == "label" else z[k].astype(np.float32)) for k in z.files}


def rnd(v, n=4):
    return [round(float(x), n) for x in np.atleast_1d(v)]


def masks(R):
    skin = R["label"] == L_SKIN
    hair = skin & (R["hair"] > 0.5)
    return {
        "skin": skin & (R["hair"] < 0.05) & (R["lip"] < 0.05) & (R["brow"] < 0.05) & (R["lash"] < 0.05)
        & (R["wet"] < 0.05) & (R["nostril"] < 0.05),
        "lip": skin & (R["lip"] > 0.5),
        "hair": hair,
        "brow": skin & (R["brow"] > 0.5),
        "lash": skin & (R["lash"] > 0.5),
        "iris": R["label"] == L_IRIS,
        "sclera": R["label"] == L_SCLERA,
    }


def record(rig_dir, out_json):
    """Measure the default look per region into a stylesheet (the configuration of the current maps)."""
    gltf, binc = read_glb(os.path.join(rig_dir, "avatar_core.glb"))
    _, img = load_maps(rig_dir)
    R = load_regions(rig_dir)
    M = masks(R)
    base, mr, em = img["base_color"], img["metallic_roughness"], img["emissive"]
    L = base @ LUM
    style = {"name": "default",
             "note": "Measured from the default maps by apply_style.py --record; regions equal to this file are "
                     "left untouched by a style.",
             "geometry_sha256": geometry_digest(gltf, binc),
             "regions": {}}
    for r in REGIONS:
        m = M[r]
        if r == "iris":                         # the iris colour itself, not the pupil or the lid over it
            m = m & (base[..., 2] > base[..., 0] + 0.15) & (base[..., 2] > 0.35)
        e = {"texels": int(m.sum()),
             "color": rnd(np.median(base[m], 0)),
             "luma": rnd(np.median(L[m])),
             "luma_range": rnd(np.percentile(L[m], [2, 98])),
             "roughness": rnd(np.percentile(mr[m][:, 1], [2, 98]), 3),
             "metallic": rnd(np.percentile(mr[m][:, 2], [2, 98]), 3)}
        if r == "iris":
            g = em[m]
            k = g.max(1) > 0.05
            e["emissive"] = rnd(np.median(g[k] / g[k].max(1, keepdims=True), 0), 3)
        style["regions"][r] = e
    os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
    json.dump(style, open(out_json, "w"), indent=2)
    print(f"recorded {out_json}: geometry {style['geometry_sha256'][:16]}..")
    for r, e in style["regions"].items():
        print(f"  {r:7s} {e['texels']:8d} texels  colour {e['color']}  roughness {e['roughness']}  metallic {e['metallic']}")


# ------------------------------------------------------------------------------- transforms
def hexcol(c):
    if isinstance(c, str):
        c = c.lstrip("#")
        return np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], np.float32) / 255.0
    return np.asarray(c, np.float32)


def recolor(base, L, d, s):
    """Target colour x relative luminance^contrast, plus a share of the original hue variation."""
    tgt = hexcol(s["color"])
    Lm = d["luma"][0]
    rel = np.clip(L / Lm, 0, 4) ** s.get("contrast", 1.0)
    out = tgt[None, :] * rel[:, None]
    dcol = np.asarray(d["color"], np.float32)
    dev = base - (L / Lm)[:, None] * dcol[None, :]
    out += s.get("hue_detail", 0.35) * dev * (float(tgt @ LUM) / Lm)
    return np.clip(out, 0, 1)


def tone(L, d, s):
    """Luminance onto a dark -> light gradient; returns colour and t (0 dark .. 1 light)."""
    lo, hi = d["luma_range"]
    t = np.clip((L - lo) / max(hi - lo, 1e-4), 0, 1) ** s.get("gamma", 1.0)
    dark, light = hexcol(s["dark"]), hexcol(s["light"])
    return dark[None, :] + (light - dark)[None, :] * t[:, None], t


def remap(x, src, dst):
    a, b = src
    c, e = dst if isinstance(dst, (list, tuple)) else (dst, dst)
    if b - a < 1e-6:
        return np.full_like(x, (c + e) / 2)
    return np.clip(c + (x - a) / (b - a) * (e - c), min(c, e), max(c, e))


def apply(style_path, rig_dir, out_dir):
    styles_dir = os.path.dirname(os.path.abspath(style_path))
    default = json.load(open(os.path.join(styles_dir, "default.json")))
    style = json.load(open(style_path))
    gltf, binc = read_glb(os.path.join(rig_dir, "avatar_core.glb"))
    dig = geometry_digest(gltf, binc)
    assert dig == default["geometry_sha256"], \
        "the GLB's mesh/rig/morphs differ from the ones default.json was recorded on: re-record or rebuild"
    raw, img = load_maps(rig_dir)
    R = load_regions(rig_dir)
    D = default["regions"]
    S = {r: style.get("regions", {}).get(r, D[r]) for r in REGIONS}
    todo = [r for r in REGIONS if S[r] != D[r]]
    print(f"style {style.get('name')}: regions changed {todo or 'none'}")
    changed = set()
    if todo:
        base = img["base_color"].reshape(-1, 3).copy()
        mr = img["metallic_roughness"].reshape(-1, 3).copy()
        em = img["emissive"].reshape(-1, 3).copy()
        lab = R["label"].reshape(-1)
        W = {k: R[k].reshape(-1) for k in ("hair", "brow", "lash", "lip", "wet", "nostril", "iris_r", "iris_a")}
        L = base @ LUM
        new_b, new_r, new_m, new_e = base.copy(), mr[:, 1].copy(), mr[:, 2].copy(), em.copy()
        skin_i = np.flatnonzero(lab == L_SKIN)
        sb, sL = base[skin_i], L[skin_i]
        out_c, out_r, out_m = sb.copy(), mr[skin_i, 1].copy(), mr[skin_i, 2].copy()

        def mix(w, c, r=None, m=None):
            nonlocal out_c, out_r, out_m
            out_c = out_c * (1 - w[:, None]) + c * w[:, None]
            if r is not None:
                out_r = out_r * (1 - w) + r * w
            if m is not None:
                out_m = out_m * (1 - w) + m * w

        # skin first (everything on the skin label), then hair / brows / lashes / lips blended on top
        if "skin" in todo:
            s = S["skin"]
            out_c = recolor(sb, sL, D["skin"], s)
            if "roughness" in s:
                out_r = remap(out_r, D["skin"]["roughness"], s["roughness"])
            if "metallic" in s:
                out_m = np.full_like(out_m, np.mean(s["metallic"]))
        for r, wk in (("hair", "hair"), ("brow", "brow"), ("lash", "lash")):
            if r not in todo:
                continue
            s = S[r]
            c, t = tone(sL, D[r], s)
            rr = remap(t, (0, 1), list(reversed(s["roughness"]))) if "roughness" in s else None
            mm = remap(t, (0, 1), s["metallic"]) if "metallic" in s else None
            mix(W[wk][skin_i], c, rr, mm)
        if "lip" in todo:
            s = S["lip"]
            c = recolor(sb, sL, D["lip"], s)
            rr = remap(mr[skin_i, 1], D["skin"]["roughness"], s["roughness"]) if "roughness" in s else None
            wl = R["lip"]
            if s.get("blur_px"):                     # soften the lip edge (the mask follows the painted colour)
                from scipy import ndimage
                wl = np.clip(ndimage.gaussian_filter(wl, s["blur_px"]) * 1.4, 0, 1)
            w = np.maximum(wl.reshape(-1)[skin_i], W["wet"][skin_i] if s.get("wetline", True) else 0)
            mix(w, c, rr, np.zeros_like(out_m))
        new_b[skin_i], new_r[skin_i], new_m[skin_i] = out_c, out_r, out_m
        if "iris" in todo:
            s = S["iris"]
            ii = np.flatnonzero(lab == L_IRIS)
            c = recolor(base[ii], L[ii], D["iris"], s) if s.get("color") != D["iris"]["color"] else base[ii]
            ef = np.ones(len(ii), np.float32)
            nf = s.get("facets", 0)
            if nf:
                rr_, aa = W["iris_r"][ii], W["iris_a"][ii]
                ph = (aa / (2 * np.pi) * nf) % 1.0
                tri = 1 - 2 * np.abs(ph - 0.5) * 2                   # -1 .. 1, sharp edges between facets
                band = np.clip((rr_ - 0.28) / 0.15, 0, 1) * np.clip((0.95 - rr_) / 0.12, 0, 1)
                f = 1 + s.get("facet_depth", 0.12) * tri * band
                c = np.clip(c * f[:, None], 0, 1)
                ef = f
            new_b[ii] = c
            if "emissive" in s:
                strength = em[ii].max(1)
                new_e[ii] = np.clip(hexcol(s["emissive"])[None, :] * (strength * ef)[:, None], 0, 1)
            if "roughness" in s:
                new_r[ii] = np.mean(s["roughness"])
        if "sclera" in todo:
            s = S["sclera"]
            si = np.flatnonzero(lab == L_SCLERA)
            if "roughness" in s:
                new_r[si] = np.mean(s["roughness"])
            if s.get("color") != D["sclera"]["color"] and "color" in s:
                new_b[si] = recolor(base[si], L[si], D["sclera"], s)
        shp = img["base_color"].shape
        out = {"base_color": new_b.reshape(shp),
               "metallic_roughness": np.stack([mr[:, 0], new_r, new_m], 1).reshape(shp),
               "emissive": new_e.reshape(shp)}
        for m, a in out.items():
            q = np.round(np.clip(a, 0, 1) * 255).astype(np.uint8)
            if not np.array_equal(q, np.round(img[m] * 255).astype(np.uint8)):
                buf = io.BytesIO()
                Image.fromarray(q, "RGB").save(buf, "PNG", optimize=False, compress_level=6)
                raw[m] = buf.getvalue()
                changed.add(m)
    os.makedirs(os.path.join(out_dir, "textures"), exist_ok=True)
    for m in MAPS:
        open(os.path.join(out_dir, "textures", m + ".png"), "wb").write(raw[m])
    glb_out = os.path.join(out_dir, "avatar_core.glb")
    if changed:
        write_glb(glb_out, gltf, binc, {m: raw[m] for m in MAPS})
    else:
        shutil.copyfile(os.path.join(rig_dir, "avatar_core.glb"), glb_out)
    g2, b2 = read_glb(glb_out)
    assert geometry_digest(g2, b2) == dig, "geometry changed while writing"
    json.dump(style, open(os.path.join(out_dir, "style.json"), "w"), indent=2)
    print(f"wrote {glb_out}; maps changed: {sorted(changed) or 'none'}; geometry digest unchanged")


if __name__ == "__main__":
    if sys.argv[1] == "--record":
        record(sys.argv[2], sys.argv[3])
    else:
        apply(sys.argv[1], sys.argv[2], sys.argv[3])
