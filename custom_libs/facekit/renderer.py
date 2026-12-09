"""GPU side of a face: the dashboard's offscreen Vulkan renderer plus what a face needs on top of it.

HeadRenderer loads a GLB on a worker thread. For a raw (unrigged) head it then builds the face in memory
(the GLB is never changed): the lid-band repaint (paint.py), the morph targets and mouth pocket (rig.py),
the eye joints (gaze) and the per-model profile and lasso edits (profile.py). A rigged GLB is used as is.
On top of the base renderer it adds head roll, gaze joints, texture and buffer re-uploads, and a camera()
that mirrors the renderer's own maths (for overlays and picking).
"""
import glob
import json
import math
import os
import time

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from scipy.spatial import cKDTree

from . import features, paint, profile, rig, wire
from .engine import vulkan_meshy_renderer as R   # the dashboard's renderer, copied (internal, not the API)

VERT_DT = [("p", "<f4", 3), ("n", "<f4", 3), ("t", "<f4", 2), ("j", "<u4", 4), ("w", "<f4", 4), ("tg", "<f4", 4)]
EYE_JOINT = {"R": 1, "L": 2}          # raw heads: joint slots for the eyes (slot 0 is the head)
log = R._log


CPU_ICD_DIRS = ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d", "/usr/local/share/vulkan/icd.d")


def use_cpu():
    """Render on the CPU with Mesa's lavapipe Vulkan driver, anti-aliasing off (4x MSAA costs about 10x on
    the CPU). Call before the first renderer is made. Returns the driver file used."""
    icds = sorted(f for d in CPU_ICD_DIRS for f in glob.glob(os.path.join(d, "lvp_icd*.json")))
    if not icds:
        raise RuntimeError("no CPU Vulkan driver (lavapipe): install mesa-vulkan-drivers")
    os.environ["VK_DRIVER_FILES"] = os.environ["VK_ICD_FILENAMES"] = icds[0]
    R.MSAA_SAMPLES = 1
    return icds[0]


class SparseDeltas:
    """Per-target position deltas, only the vertices each target moves (CPU copy for overlays/picking)."""

    def __init__(self, dense):
        self.ids, self.vals = [], []
        for d in dense:
            self.ids.append(None)
            self.vals.append(None)
            self.set(len(self.ids) - 1, d)

    def set(self, t, d):
        ids = np.nonzero(np.abs(d).max(1) > 1e-7)[0]
        self.ids[t], self.vals[t] = ids, np.asarray(d[ids], np.float32)

    def gather(self, t, vi):
        ids, out = self.ids[t], np.zeros((len(vi), 3))
        if len(ids):
            pos = np.clip(np.searchsorted(ids, vi), 0, len(ids) - 1)
            ok = ids[pos] == vi
            out[ok] = self.vals[t][pos[ok]]
        return out

    def counts(self):
        return [len(i) for i in self.ids]


def mip_chain(img):
    """The renderer's mip chain for one level-0 image."""
    mips = [img]
    while mips[-1].width() > 1 or mips[-1].height() > 1:
        last = mips[-1]
        mips.append(last.scaled(max(1, last.width() // 2), max(1, last.height() // 2),
                                Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
                                ).convertToFormat(img.format()))
    return mips


def _arr(img):
    assert img.format() == QImage.Format.Format_RGBA8888
    return np.frombuffer(bytes(img.constBits()), np.uint8).reshape(img.height(), img.width(), 4).copy()


def _img(a):
    h, w = a.shape[:2]
    return QImage(a.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()


def black_patch(m, uv, size=0.02, sets=()):
    """Paint a small square in an unused part of the UV atlas (in memory, every mip): base colour black,
    metallic-roughness R (the shader's AO) 0, rough, not metallic. Returns its centre UV for the pocket."""
    from scipy import ndimage
    G = 512
    cov = np.zeros((G, G), bool)
    ij = np.clip((uv * G).astype(int), 0, G - 1)
    cov[ij[:, 1], ij[:, 0]] = True
    cov = ndimage.binary_dilation(cov, iterations=4)
    cov[[0, -1], :] = cov[:, [0, -1]] = True             # keep clear of the atlas edge (REPEAT sampling)
    dist = ndimage.distance_transform_edt(~cov)
    r, c = np.unravel_index(dist.argmax(), dist.shape)
    half = min(size, (dist[r, c] - 2) / G)
    if half <= 1.0 / G:
        raise RuntimeError("no free area in the UV atlas for the mouth pocket")
    cu, cv = (c + 0.5) / G, (r + 0.5) / G
    for key, colour in (("base", QColor(3, 3, 4)), ("mr", QColor(0, 255, 0))):
        for img in [im for mips in [m.textures[key][0]] + [st[key] for st in sets] for im in mips]:
            w, h = img.width(), img.height()
            x0, x1 = int((cu - half) * w), max(int((cu - half) * w) + 1, int(np.ceil((cu + half) * w)))
            y0, y1 = int((cv - half) * h), max(int((cv - half) * h) + 1, int(np.ceil((cv + half) * h)))
            p = QPainter(img)
            p.fillRect(x0, y0, x1 - x0, y1 - y0, colour)
            p.end()
    return (float(cu), float(cv))


class HeadRenderer(R.MeshyModelRenderer):
    """The dashboard renderer plus the in-memory face; overlay geometry is prepared on the load thread."""

    def __init__(self, path, low_mem=False):
        self.low_mem = low_mem        # drop the 4K level of the base and normal maps (2 GB GPUs)
        self.feats = None
        self.rig_error = None
        self.tex_sets = None          # {"band": {...}, "clean": {...}}: level-0..n mips of base and mr
        self.tex_img = {}             # id(mips) -> VkImage, filled when the renderer uploads them
        self.lid_band = False         # False = the band is repainted
        self._tex_shown = None
        self.kind = None              # "raw" (face built here) or "rigged" (the GLB's own morphs and bones)
        self.roll = 0.0               # head roll (rad), about the model's centre
        self.gaze = {"R": (0.0, 0.0), "L": (0.0, 0.0)}    # per eye (yaw, pitch), raw heads
        self.eye_centres = {}         # tag -> centre (mesh space), when the eye joints are set up
        self.eye_verts = 0
        self.names = []               # the model's morph target names, in GPU order
        self.pos_deltas = None        # raw heads: SparseDeltas of each target
        self.style = None             # the style folder worn (extract_head_styles), None: the GLB's own maps
        self._pending_style = None
        self._tex_vk = {}             # texture key -> its VkImage on the GPU
        self._style_cache = {}        # style folder -> its loaded map sets
        super().__init__(path)

    # --- texture swap (the lid band toggle)
    def _image(self, *a, **k):
        res = super()._image(*a, **k)
        self._last_image = res[0]
        return res

    def _texture(self, mips, srgb):
        view = super()._texture(mips, srgb)
        self.tex_img[id(mips)] = self._last_image
        return view

    def _reupload(self, img, mips):
        """Write a whole mip chain over an existing sampled image (same size and format)."""
        vk = R.vk
        blobs = [bytes(mm.constBits())[: mm.width() * mm.height() * 4] for mm in mips]
        total = sum(len(b) for b in blobs)
        host = vk.VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | vk.VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
        sbuf, smem = self._buffer(total, vk.VK_BUFFER_USAGE_TRANSFER_SRC_BIT, host, keep=False)
        ptr = vk.vkMapMemory(self.device, smem, 0, total, 0)
        regions, off = [], 0
        for level, (mm, blob) in enumerate(zip(mips, blobs)):
            ptr[off:off + len(blob)] = blob
            regions.append(vk.VkBufferImageCopy(
                bufferOffset=off, bufferRowLength=0, bufferImageHeight=0,
                imageSubresource=vk.VkImageSubresourceLayers(aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, mipLevel=level,
                                                             baseArrayLayer=0, layerCount=1),
                imageOffset=vk.VkOffset3D(x=0, y=0, z=0), imageExtent=vk.VkExtent3D(width=mm.width(), height=mm.height(), depth=1)))
            off += len(blob)
        vk.vkUnmapMemory(self.device, smem)
        cmd, n = self.cmd, len(mips)
        vk.vkBeginCommandBuffer(cmd, vk.VkCommandBufferBeginInfo(flags=vk.VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT))
        self._barrier(cmd, img, vk.VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                      vk.VK_ACCESS_SHADER_READ_BIT, vk.VK_ACCESS_TRANSFER_WRITE_BIT, vk.VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT,
                      vk.VK_PIPELINE_STAGE_TRANSFER_BIT, n)
        vk.vkCmdCopyBufferToImage(cmd, sbuf, img, vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, len(regions), regions)
        self._barrier(cmd, img, vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, vk.VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                      vk.VK_ACCESS_TRANSFER_WRITE_BIT, vk.VK_ACCESS_SHADER_READ_BIT, vk.VK_PIPELINE_STAGE_TRANSFER_BIT,
                      vk.VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, n)
        vk.vkEndCommandBuffer(cmd)
        self._submit_and_wait()
        vk.vkDestroyBuffer(self.device, sbuf, None)
        vk.vkFreeMemory(self.device, smem, None)

    def upload_buffer_slice(self, buf, offset, data):
        """Copy bytes into part of a device-local buffer (e.g. one morph target's slice)."""
        vk = R.vk
        host = vk.VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | vk.VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
        sbuf, smem = self._buffer(len(data), vk.VK_BUFFER_USAGE_TRANSFER_SRC_BIT, host, keep=False)
        ptr = vk.vkMapMemory(self.device, smem, 0, len(data), 0)
        vk.ffi.memmove(ptr, data, len(data))
        vk.vkUnmapMemory(self.device, smem)
        vk.vkBeginCommandBuffer(self.cmd, vk.VkCommandBufferBeginInfo(flags=vk.VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT))
        vk.vkCmdCopyBuffer(self.cmd, sbuf, buf, 1, [vk.VkBufferCopy(srcOffset=0, dstOffset=offset, size=len(data))])
        vk.vkEndCommandBuffer(self.cmd)
        self._submit_and_wait()
        vk.vkDestroyBuffer(self.device, sbuf, None)
        vk.vkFreeMemory(self.device, smem, None)

    def suspend(self):
        super().suspend()
        self.tex_img = {}             # re-filled by the next upload
        self._tex_vk = {}
        self._tex_shown = None        # whatever was uploaded, send the wanted set again

    def _init_vulkan(self):
        m = self._model
        ids = {id(mips): name for name, (mips, _) in (m.textures or {}).items()}
        super()._init_vulkan()
        self._tex_vk = {ids[i]: img for i, img in self.tex_img.items() if i in ids}

    # --- styles: the same mesh wearing another head's maps (see bin/extract_head_styles)
    def apply_style(self, folder):
        """Wear the maps in `folder` (None: the GLB's own). Applied on the next render, once loaded."""
        self._pending_style = folder or ""

    def _load_style(self, folder):
        meta = json.load(open(os.path.join(folder, "style.json")))
        sets = {"band": {}, "clean": {}}
        for k in ("base", "mr", "normal"):
            if k not in self._own_sets["clean"] or k + "_clean" not in meta["files"]:
                continue                              # only maps the head swaps (same size and format)
            for tag, st in (("", "band"), ("_clean", "clean")):
                img = QImage(os.path.join(folder, meta["files"][k + tag]))
                if img.isNull():
                    raise RuntimeError(f"cannot read {meta['files'][k + tag]}")
                img = img.convertToFormat(QImage.Format.Format_RGBA8888)
                if self.low_mem and k in ("base", "normal") and img.width() > 2048:
                    img = img.scaled(img.width() // 2, img.height() // 2, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                sets[st][k] = mip_chain(img)
        return sets

    def _switch_style(self):
        folder, self._pending_style = self._pending_style, None
        t0 = time.monotonic()
        if folder:
            if folder not in self._style_cache:        # kept: switching back is instant
                self._style_cache[folder] = self._load_style(folder)
            sets = self._style_cache[folder]
            for st in ("band", "clean"):               # a map the style lacks: the head's own
                for k, mips in self._own_sets[st].items():
                    sets[st].setdefault(k, mips)
        else:
            sets = self._own_sets
        self.tex_sets, self.style = sets, folder or None
        m = self._model
        if m.textures is not None:                # not uploaded yet (or kept): the upload sends these
            for k, mips in sets["band" if self.lid_band else "clean"].items():
                m.textures[k] = (mips, m.textures[k][1])
        log(f"style {os.path.basename(folder) if folder else 'own'} in {time.monotonic() - t0:.2f}s")

    def render(self, width, height, pose=None, mode="textured"):
        if self._pending_style is not None and self._model is not None and self.tex_sets:
            try:
                self._switch_style()
            except Exception as exc:              # noqa: BLE001  keep the maps it has
                self._pending_style = None
                log(f"WARNING: style not applied: {exc!r}")
        img = super().render(width, height, pose=pose, mode=mode)
        if self._ready and self.tex_sets and self._tex_shown != (self.lid_band, self.style):
            want = self.tex_sets["band" if self.lid_band else "clean"]
            for key, mips in want.items():
                self._reupload(self._tex_vk[key], mips)
            self._tex_shown = (self.lid_band, self.style)
            img = super().render(width, height, pose=pose, mode=mode)
        return img

    def _load(self):
        # the renderer starts as soon as _model is set, so attach the face motions first
        try:
            m = R.GlbModel(self.path)
        except Exception as exc:
            self._load_error = exc
            return
        self.kind = "rigged" if (m.target_names or m.skin_joints) else "raw"
        if self.kind == "raw":
            self._rig(m)
        else:
            self.names = list(m.target_names)
        self._wire(m)
        base = m.posed_joints
        m.posed_joints = lambda bones, rot: self._posed(base, bones, rot)
        self._model = m

    def _wire(self, m):
        """Wireframe data (facekit.wire): a lighter triangle set for dense heads, eyeball/brow/eye-zone flags."""
        try:
            t0 = time.monotonic()
            vtx = np.frombuffer(m.vertices, dtype=VERT_DT)
            P = vtx["p"].astype(np.float64)
            dt = np.uint32 if m.index_type == R.vk.VK_INDEX_TYPE_UINT32 else np.uint16
            idx = np.frombuffer(m.indices, dtype=dt).reshape(-1, 3).astype(np.int64)
            base_img = m.textures["base"][0][0] if m.textures and "base" in m.textures else None
            emis_img = m.textures["emissive"][0][0] if m.textures and "emissive" in m.textures else None
            N, UV = vtx["n"].astype(np.float64), vtx["t"].astype(np.float64)
            names = list(m.target_names)
            d = (np.frombuffer(m.morph_deltas, np.float32).reshape(len(names), m.vertex_count, 2, 4)[:, :, 0, :3]
                 if names and m.morph_deltas else None)
            if self.kind == "raw":
                eyes = [np.nonzero((vtx["j"][:, 1] == EYE_JOINT[t]) & (vtx["w"][:, 1] > 0.3))[0] for t in ("R", "L")]
                specs = [(f"blink_{t}", f"blink_mid_{t}", e, EYE_JOINT[t]) for t, e in zip(("R", "L"), eyes)]
                reg, n_brow, brow = wire.regions(P, N, UV, base_img, eyes, eyeball=True)
            else:
                specs = [("eyeBlinkRight", None, None, None), ("eyeBlinkLeft", None, None, None)]
                eyes = [wire.blink_patch(d, names, b) for b, *_ in specs if d is not None and b in names]
                reg, n_brow, brow = wire.regions(P, N, UV, base_img, eyes, deltas=d, names=names)
            m.wire_eyes = wire.eye_shapes(P, N, d, names, specs, uv=UV, idx=idx, base_img=base_img,
                                          emissive_img=emis_img) if d is not None else []
            # the mouth pocket (raw heads: appended after the head's own vertices) is no wire: it only fills,
            # invisibly, so the oral cavity is clean and still hides the wires behind it
            n_head = len(P) - (self.mouth["pocket_verts"] if self.kind == "raw" and getattr(self, "mouth", None) else 0)
            cav = (idx >= n_head).any(1)
            idx, pocket = idx[~cav], idx[cav]
            st = os.stat(self.path)
            m.wire_tris = wire.wire_tris(P, idx, key=f"{self.path}:{st.st_size}:{st.st_mtime}:{len(idx)}")
            m.wire_region = reg
            fill = wire.eye_fill_tris(P, idx, m.wire_tris, m.wire_eyes, reg) if m.wire_eyes else m.wire_tris
            m.wire_fill = np.r_[np.asarray(fill, np.int64), pocket] if len(pocket) else fill
            m.wire_brows = wire.brow_shapes(P, N, reg)
            log(f"wireframe data in {time.monotonic() - t0:.1f}s: {len(m.wire_tris)} triangles, brows {n_brow} verts, "
                f"eyes: " + ", ".join(f"{e['blink']} {2 * e['hw']:.3f} wide" for e in m.wire_eyes) + f", {len(m.wire_brows)} brow shapes")
        except Exception as exc:                # the textured head must not depend on this
            log(f"WARNING: wireframe data failed ({exc!r}); using the plain wireframe")
            m.wire_tris = None

    def _posed(self, base, bones, rot):
        """The renderer's joint matrices, plus head roll and the eye joints."""
        m = self._model
        if self.roll:
            to_c, from_c = np.eye(4), np.eye(4)
            to_c[:3, 3], from_c[:3, 3] = m.centre, -m.centre
            rot = to_c @ R.euler_matrix(0.0, 0.0, self.roll) @ from_c @ rot
        out = base(bones, rot)
        for tag, c in self.eye_centres.items():
            yaw, pitch = self.gaze[tag]
            to_c, from_c = np.eye(4), np.eye(4)
            to_c[:3, 3], from_c[:3, 3] = c, -c
            out[EYE_JOINT[tag]] = out[0] @ to_c @ R.euler_matrix(-pitch, yaw, 0.0) @ from_c
        return out

    def _rig(self, m):
        try:
            t0 = time.monotonic()
            vtx = np.frombuffer(m.vertices, dtype=VERT_DT).copy()
            P = vtx["p"].astype(np.float64)
            self.normals = vtx["n"].astype(np.float64)
            dt = np.uint32 if m.index_type == R.vk.VK_INDEX_TYPE_UINT32 else np.uint16
            idx = np.frombuffer(m.indices, dtype=dt).reshape(-1, 3).astype(np.int64)
            self.feats = features.load(self.path)
            front = P[:, 2] > 0.2
            self._front_xy = cKDTree(P[front, :2])
            self._front_z = P[front, 2]
            # eye-opening curves: the saved per-model profile if there is one, else the detection
            self.curves, saved = profile.load_profile(self.path, self.feats)
            profile.apply(self.feats, self.curves, self.surface_z)
            if saved:
                log("eye curves from the saved profile")
            built = rig.build(P, idx, self.feats)
            # lasso edits: triangles removed in the viewer, made degenerate (in memory only)
            self.ia = built["idx"].copy()
            self.ia_orig = built["idx"].copy()
            self.removed = profile.load_edits(self.path)
            for ids in self.removed:
                ids = np.array(ids, np.int64)
                self.ia[ids] = self.ia[ids][:, :1]
            built["idx"] = self.ia
            # eyes: the light band painted on each lower lid is repainted (both versions kept for the toggle)
            t1 = time.monotonic()
            base0, mr0, nrm0 = (m.textures[k][0][0] for k in ("base", "mr", "normal"))
            eyes = {"R": self.feats["eyes"][0], "L": self.feats["eyes"][1]}
            narr = _arr(nrm0) if nrm0.format() == QImage.Format.Format_RGBA8888 else None
            nb, nm, nn, binfo = paint.lid_band(P, vtx["t"].astype(np.float64), idx, eyes, _arr(base0), _arr(mr0), narr)
            keys = ("base", "mr", "normal") if nn is not None else ("base", "mr")
            band = {k: m.textures[k][0] for k in keys}
            clean = {"base": mip_chain(_img(nb)), "mr": mip_chain(_img(nm))}
            if nn is not None:
                clean["normal"] = mip_chain(_img(nn))
            del nb, nm, nn
            self.tex_sets = {"band": band, "clean": clean}
            if self.low_mem:
                for st in (band, clean):
                    for k in ("base", "normal"):
                        if k in st and len(st[k]) > 1 and st[k][0].width() > 2048:
                            st[k] = st[k][1:]
                log("low GPU memory: base and normal maps at half size")
            for k in keys:
                m.textures[k] = (clean[k], m.textures[k][1])
            self._own_sets = self.tex_sets
            self._tex_shown = (False, None)
            log(f"lid band: {binfo['base_texels']} base / {binfo['mr_texels']} MR texels repainted "
                   f"in {time.monotonic() - t1:.1f}s")
            # gaze: the eyeball inside each opening is skinned to its own joint (slot 1 right, 2 left)
            for tag, e in eyes.items():
                we = rig.eye_weights(P, e).astype(np.float32)
                sel = we > 0
                vtx["j"][sel, 1] = EYE_JOINT[tag]
                vtx["w"][sel, 0], vtx["w"][sel, 1] = 1.0 - we[sel], we[sel]
                self.eye_centres[tag] = np.array(e["centre"], np.float64)
                self.eye_verts += int(sel.sum())
            # mouth: the seam strip is cut and the pocket appended, all in memory
            uv = black_patch(m, vtx["t"], sets=(band,))
            self.mouth_uv = tuple(float(c) for c in uv)
            extra = np.zeros(len(built["pocket_pos"]), dtype=VERT_DT)
            extra["p"], extra["n"], extra["t"] = built["pocket_pos"], built["pocket_normals"], uv
            extra["w"][:, 0] = 1.0
            m.vertices = vtx.tobytes() + extra.tobytes()
            m.vertex_count = len(vtx) + len(extra)
            self.Pa = np.r_[P, built["pocket_pos"]]
            m.indices = built["idx"].astype(np.uint32).tobytes()
            m.index_type = R.vk.VK_INDEX_TYPE_UINT32
            m.index_count = built["idx"].size
            if self.low_mem:                       # 2 GB GPU: no in-between correctives (about 53 MB)
                keep = [i for i, n in enumerate(built["names"]) if not n.startswith("blink_mid")]
                built["names"] = [built["names"][i] for i in keep]
                built["deltas"] = built["deltas"][keep]
                log("low GPU memory: blink in-between correctives left out")
            m.target_names, m.morph_deltas = list(built["names"]), built["deltas"].tobytes()
            self.mouth = built["info"]
            # overlay points follow the morphs through their nearest head vertex
            self.tree = cKDTree(P)
            self.pos_deltas = SparseDeltas(built["deltas"][:, :, 0, :3])
            self.names = list(built["names"])
            i = built["info"]
            moved = self.pos_deltas.counts()
            log(f"face rig: {len(built['names'])} motions in {time.monotonic() - t0:.1f}s; mouth cut "
                f"{i['cut']} tris, pocket {i['pocket_verts']} verts / {i['pocket_tris']} tris at uv {uv}; "
                f"eye joints {self.eye_verts} verts; targets move {min(moved)}-{max(moved)} of {len(self.Pa)} verts")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self.rig_error = exc
            log(f"WARNING: face rig not built: {exc!r} (model shown without face controls)")

    def surface_z(self, xy):
        """Front-most surface depth under model-space (x, y) points."""
        _, nn = self._front_xy.query(np.atleast_2d(xy), k=8)
        return self._front_z[nn].max(1)

    def rebuild_blink(self, tag):
        """Rebuild one eye's blink and its corrective from the current curves and upload only their slices."""
        t0 = time.monotonic()
        profile.apply(self.feats, self.curves, self.surface_z)
        eye = self.feats["eyes"][0 if tag == "R" else 1]
        full, corr = rig.blink_slices(self.Pa, self.ia_orig, eye)
        V = len(self.Pa)
        for name, sl in ((f"blink_{tag}", full), (f"blink_mid_{tag}", corr)):
            if name not in self.names:
                continue
            t = self.names.index(name)
            self.upload_buffer_slice(self.mbuf, t * V * 32, np.ascontiguousarray(sl, np.float32).tobytes())
            self.pos_deltas.set(t, sl[:, 0, :3])
        log(f"blink {tag} rebuilt from the curves in {time.monotonic() - t0:.1f}s")

    def set_removed(self, removed):
        """Apply a list of removed-triangle batches to the index buffer (from the untouched rig indices)."""
        ia = self.ia_orig.copy()
        for ids in removed:
            ids = np.array(ids, np.int64)
            ia[ids] = ia[ids][:, :1]
        self.ia = ia
        self.removed = removed
        self.upload_buffer_slice(self.ibuf, 0, ia.astype(np.uint32).tobytes())

    def camera(self, w, h, yaw, pitch, roll=None):
        """The renderer's own camera (same maths as _write_ubo) -> (view, proj, model_rot, eye).
        roll: head roll (default: the current one)."""
        m = self._model
        lo, hi = m.bounds_min, m.bounds_max
        centre = (lo + hi) / 2.0
        half = (hi - lo) / 2.0 * R.FIT_MARGIN
        t = math.tan(R.FOV_Y / 2.0)
        dist = max(half[1] / t, half[0] / (t * w / h)) + half[2]
        eye = centre + np.array([0.0, 0.0, dist])
        view = np.eye(4)
        view[:3, 3] = -eye
        near, far = max(0.01, dist - half[2] * 3), dist + half[2] * 3
        f = max(1.0, self.zoom) / t
        proj = np.array([[f / (w / h), 0, 0, 0], [0, -f, 0, 0],
                         [0, 0, far / (near - far), near * far / (near - far)], [0, 0, -1, 0]])
        proj[0, 2], proj[1, 2] = -self.pan[0], -self.pan[1]
        to_c, from_c = np.eye(4), np.eye(4)
        to_c[:3, 3], from_c[:3, 3] = m.centre, -m.centre
        roll = self.roll if roll is None else roll
        model_rot = to_c @ R.euler_matrix(0.0, 0.0, roll) @ R.euler_matrix(pitch, yaw, 0.0) @ from_c @ m.model
        return view, proj, model_rot, eye


