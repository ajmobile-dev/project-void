"""Offscreen Vulkan renderer for the rigged Meshy GLB shown in Column 3 of vulkan_window.py.

The model is rendered into an offscreen R8G8B8A8_UNORM image cleared to (0, 0, 0, 0), copied back to
host memory and returned as a premultiplied QImage, which the window paints into Column 3. Nothing is
presented to a Wayland surface, so there are no subsurface, z-order or input conflicts.

GLB parsing and texture decoding run on a worker thread; all Vulkan calls run on the caller's thread.
"""

import json
import math
import os
import struct
import subprocess
import sys
import threading
import time

import numpy as np
import vulkan as vk
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

SHADER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shaders")
# Per-channel texture limits (rendering-instructions.md 6): full 4K detail for colour and normal maps.
TEXTURE_MAX = {"base": 4096, "normal": 4096, "mr": 2048, "emissive": 2048}
MSAA_SAMPLES = 4            # on-GPU resolve before readback; falls back to 1 if unsupported
MAX_ANISOTROPY = 16.0
VERTEX_STRIDE = 80          # pos 12 | normal 12 | uv 8 | joints uvec4 16 | weights 16 | tangent 16 (xyz, w sign; 0 = none)
EYE_VEC4 = 12               # wireframe eyes: vec4s per eye in the UBO (see meshy_wire2_eyes.glsl)
UBO_SIZE = 800 + 4 * EYE_VEC4 * 16   # view, proj, joints[8], cameraPos, baseColor, emissive, mrn, morphWeights[4],
                            # morphInfo, wireInfo (head centre, radius), shapes[4 * EYE_VEC4]: 2 eyes, 2 brows
WIRE_STREAM = np.dtype([("src", "<u4"), ("flags", "<u4"), ("edge", "<f4", 3)])   # wireframe 2 vertex: 20 bytes
MAX_MORPHS = 16             # GLB targets beyond this are dropped (logged once)
MAX_JOINTS = 8
FOV_Y = math.radians(24.0)
FIT_MARGIN = 1.08


def _log(msg: str) -> None:
    print(f"[meshy] {msg}", file=sys.stderr, flush=True)


# ----------------------------------------------------------------------------------------- math

def euler_matrix(pitch, yaw, roll):
    """4x4 rotation: X (pitch), then Y (yaw), then Z (roll), applied as Rz @ Ry @ Rx."""
    cx, sx, cy, sy, cz, sz = math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw), math.cos(roll), math.sin(roll)
    rx = np.array([[1, 0, 0, 0], [0, cx, -sx, 0], [0, sx, cx, 0], [0, 0, 0, 1]])
    ry = np.array([[cy, 0, sy, 0], [0, 1, 0, 0], [-sy, 0, cy, 0], [0, 0, 0, 1]])
    rz = np.array([[cz, -sz, 0, 0], [sz, cz, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
    return rz @ ry @ rx


# ----------------------------------------------------------------------------------------- GLB

class GlbModel:
    """CPU-side data of the GLB: interleaved vertices, indices, joint matrices, textures."""

    COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
    DTYPES = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}

    def __init__(self, path: str) -> None:
        data = open(path, "rb").read()
        magic, _, _ = struct.unpack_from("<4sII", data, 0)
        if magic != b"glTF":
            raise ValueError(f"{path} is not a GLB file")
        json_len = struct.unpack_from("<I", data, 12)[0]
        self.gltf = gltf = json.loads(data[20:20 + json_len])
        self._data, self._bin = data, 20 + json_len + 8

        mesh_node = next(i for i, n in enumerate(gltf["nodes"]) if "mesh" in n)
        prim = gltf["meshes"][gltf["nodes"][mesh_node]["mesh"]]["primitives"][0]
        attrs = prim["attributes"]
        pos = self._read(attrs["POSITION"]).astype(np.float32)
        count = len(pos)
        normal = self._read(attrs["NORMAL"]).astype(np.float32)
        uv = self._read(attrs["TEXCOORD_0"]).astype(np.float32) if "TEXCOORD_0" in attrs else np.zeros((count, 2), np.float32)
        if "JOINTS_0" in attrs:
            joints = self._read(attrs["JOINTS_0"]).astype(np.uint32)
            weights = self._read(attrs["WEIGHTS_0"]).astype(np.float32)
        else:
            joints = np.zeros((count, 4), np.uint32)
            weights = np.tile(np.array([1, 0, 0, 0], np.float32), (count, 1))

        # glTF TANGENT (MikkTSpace, w = bitangent sign); a GLB without it keeps the screen-derivative frame
        tangent = self._read(attrs["TANGENT"]).astype(np.float32) if "TANGENT" in attrs else np.zeros((count, 4), np.float32)
        self.has_tangents = "TANGENT" in attrs
        vtx = np.zeros(count, dtype=[("p", "<f4", 3), ("n", "<f4", 3), ("t", "<f4", 2), ("j", "<u4", 4), ("w", "<f4", 4),
                                     ("tg", "<f4", 4)])
        vtx["p"], vtx["n"], vtx["t"], vtx["j"], vtx["w"], vtx["tg"] = pos, normal, uv, joints, weights, tangent
        assert vtx.itemsize == VERTEX_STRIDE
        self.vertices = vtx.tobytes()
        idx = self._read(prim["indices"]).ravel()
        self.index_type = vk.VK_INDEX_TYPE_UINT16 if idx.dtype == np.uint16 else vk.VK_INDEX_TYPE_UINT32
        self.indices = idx.tobytes()
        self.index_count = len(idx)
        self.vertex_count = count

        # Joint matrices in the bind pose: inverse(meshGlobal) * jointGlobal * inverseBind (glTF 2.0).
        parents = {c: i for i, n in enumerate(gltf["nodes"]) for c in n.get("children", [])}
        globals_ = {}

        def global_of(i):
            if i not in globals_:
                local = self._local(gltf["nodes"][i])
                globals_[i] = global_of(parents[i]) @ local if i in parents else local
            return globals_[i]

        self.joints = np.tile(np.eye(4, dtype=np.float64), (MAX_JOINTS, 1, 1))
        self.parents = parents
        self.node_locals = [self._local(n) for n in gltf["nodes"]]
        self.node_names = [n.get("name", f"node{i}") for i, n in enumerate(gltf["nodes"])]
        self.skin_joints, self.ibm = [], None
        skin_index = gltf["nodes"][mesh_node].get("skin")
        if skin_index is not None:
            skin = gltf["skins"][skin_index]
            self.ibm = self._read(skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1).astype(np.float64)
            self.mesh_inv = np.linalg.inv(global_of(mesh_node))
            self.skin_joints = skin["joints"][:MAX_JOINTS]
            for j, node in enumerate(self.skin_joints):
                self.joints[j] = self.mesh_inv @ global_of(node) @ self.ibm[j]
            self.model = np.eye(4)
        else:
            self.model = global_of(mesh_node)
            self.joints[0] = self.model

        # Morph targets: dense deltas[(t * V + v) * 2 + {0 position, 1 normal}] as vec4.
        mesh = gltf["meshes"][gltf["nodes"][mesh_node]["mesh"]]
        if len(prim.get("targets", [])) > MAX_MORPHS:
            _log(f"WARNING: GLB has {len(prim['targets'])} morph targets; only the first {MAX_MORPHS} are used")
        targets = prim.get("targets", [])[:MAX_MORPHS]
        names = mesh.get("extras", {}).get("targetNames", [])
        self.target_names = [names[t] if t < len(names) else f"target{t}" for t in range(len(targets))]
        deltas = np.zeros((max(1, len(targets)), count, 2, 4), np.float32)
        for t, target in enumerate(targets):
            deltas[t, :, 0, :3] = self._read(target["POSITION"])
            if "NORMAL" in target:
                deltas[t, :, 1, :3] = self._read(target["NORMAL"])
        self.morph_deltas = deltas.tobytes()

        acc = gltf["accessors"][attrs["POSITION"]]
        corners = np.array([[x, y, z, 1.0] for x in (acc["min"][0], acc["max"][0])
                            for y in (acc["min"][1], acc["max"][1]) for z in (acc["min"][2], acc["max"][2])])
        world = (self.joints[0] @ corners.T).T[:, :3] if skin_index is not None else (self.model @ corners.T).T[:, :3]
        self.bounds_min, self.bounds_max = world.min(0), world.max(0)
        self.centre = (self.bounds_min + self.bounds_max) / 2.0

        mat = gltf["materials"][prim.get("material", 0)] if gltf.get("materials") else {}
        pbr = mat.get("pbrMetallicRoughness", {})
        self.base_color_factor = pbr.get("baseColorFactor", [1, 1, 1, 1])
        self.metallic_factor = pbr.get("metallicFactor", 1.0)
        self.roughness_factor = pbr.get("roughnessFactor", 1.0)
        strength = mat.get("extensions", {}).get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1.0)
        self.emissive_factor = [c * strength for c in mat.get("emissiveFactor", [0, 0, 0])]
        extras = mat.get("extras", {})
        self.skin_sss = float(extras.get("avatar_skin_sss", 0.0))   # 0 = hard-surface (cyborg)
        # Skin path (head avatar, fix-immediately.md Directive 5): dielectric F0 from the material extras,
        # front-face normals and geometric specular anti-aliasing. 0 = the cyborg's original shading.
        self.skin_f0 = float(extras.get("avatar_skin_f0", 0.0))
        self.normal_scale = mat.get("normalTexture", {}).get("scale", 1.0)
        # A material may ask for all of its maps at one size (the head: a single 4K atlas).
        tex_max = dict(TEXTURE_MAX)
        if extras.get("avatar_texture_max"):
            tex_max = {k: int(extras["avatar_texture_max"]) for k in tex_max}
        # name -> (list of mip QImages or None, srgb)
        self.textures = {
            "base": (self._texture(pbr.get("baseColorTexture"), (255, 255, 255, 255), tex_max["base"]), True),
            "mr": (self._texture(pbr.get("metallicRoughnessTexture"), (255, 255, 255, 255), tex_max["mr"]), False),
            "normal": (self._texture(mat.get("normalTexture"), (128, 128, 255, 255), tex_max["normal"]), False),
            "emissive": (self._texture(mat.get("emissiveTexture"), (255, 255, 255, 255), tex_max["emissive"]), True),
        }
        self._data = None

    def posed_joints(self, bone_rotations, model_rotation):
        """Joint matrices with extra local rotations (radians: pitch X, yaw Y, roll Z) per bone name,
        then the whole model rotated about its bounds centre by model_rotation (4x4)."""
        if not self.skin_joints:
            out = self.joints.copy()
            out[0] = model_rotation @ self.model
            return out
        cache = {}

        def global_of(i):
            if i not in cache:
                local = self.node_locals[i]
                rot = bone_rotations.get(self.node_names[i])
                if rot is not None:
                    local = local @ euler_matrix(*rot)
                cache[i] = global_of(self.parents[i]) @ local if i in self.parents else local
            return cache[i]

        out = np.tile(np.eye(4), (MAX_JOINTS, 1, 1))
        for j, node in enumerate(self.skin_joints):
            out[j] = model_rotation @ self.mesh_inv @ global_of(node) @ self.ibm[j]
        return out

    @staticmethod
    def _local(node):
        if "matrix" in node:
            return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
        t = node.get("translation", [0, 0, 0])
        x, y, z, w = node.get("rotation", [0, 0, 0, 1])
        s = node.get("scale", [1, 1, 1])
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        m = np.eye(4)
        m[:3, :3] = r * np.array(s)
        m[:3, 3] = t
        return m

    def _view(self, view_index, offset, dtype, count, ncomp):
        view = self.gltf["bufferViews"][view_index]
        size = np.dtype(dtype).itemsize * ncomp
        stride = view.get("byteStride") or size
        start = self._bin + view.get("byteOffset", 0) + offset
        raw = np.frombuffer(self._data, np.uint8, count=stride * (count - 1) + size, offset=start)
        rows = np.lib.stride_tricks.as_strided(raw, (count, size), (stride, 1))
        return rows.copy().view(dtype).reshape(count, ncomp)

    def _read(self, index):
        acc = self.gltf["accessors"][index]
        ncomp, dtype = self.COMPONENTS[acc["type"]], self.DTYPES[acc["componentType"]]
        if "bufferView" in acc:
            out = self._view(acc["bufferView"], acc.get("byteOffset", 0), dtype, acc["count"], ncomp)
        else:
            out = np.zeros((acc["count"], ncomp), dtype)
        sparse = acc.get("sparse")
        if sparse:                       # morph targets are exported as sparse accessors
            ind, val = sparse["indices"], sparse["values"]
            ids = self._view(ind["bufferView"], ind.get("byteOffset", 0), self.DTYPES[ind["componentType"]], sparse["count"], 1)
            out = out.copy()
            out[ids[:, 0].astype(np.int64)] = self._view(val["bufferView"], val.get("byteOffset", 0), dtype, sparse["count"], ncomp)
        if acc.get("normalized"):
            out = out.astype(np.float32) / np.iinfo(dtype).max
        return out

    def _texture(self, ref, fallback, max_size):
        if not ref:
            img = QImage(1, 1, QImage.Format.Format_RGBA8888)
            img.fill(int.from_bytes(bytes(fallback[::-1]), "big"))
            return [img]
        image = self.gltf["images"][self.gltf["textures"][ref["index"]]["source"]]
        view = self.gltf["bufferViews"][image["bufferView"]]
        start = self._bin + view.get("byteOffset", 0)
        img = QImage.fromData(self._data[start:start + view["byteLength"]])
        if img.isNull():
            raise ValueError(f"could not decode texture image {ref['index']}")
        # 16-bit maps (the head's normal map) stay 16-bit end to end; everything else is RGBA8
        wide = img.depth() == 64 or img.format() in (QImage.Format.Format_RGBX64, QImage.Format.Format_RGBA64,
                                                       QImage.Format.Format_Grayscale16)
        img = img.convertToFormat(QImage.Format.Format_RGBA64 if wide else QImage.Format.Format_RGBA8888)
        if max(img.width(), img.height()) > max_size:
            img = img.scaled(max_size, max_size, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        mips = [img]
        while mips[-1].width() > 1 or mips[-1].height() > 1:
            last = mips[-1]
            mips.append(last.scaled(max(1, last.width() // 2), max(1, last.height() // 2),
                                    Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
                                    ).convertToFormat(img.format()))
        return mips


# ------------------------------------------------------------------------------------- renderer

class MeshyModelRenderer:
    """Loads the GLB in the background, then renders it on demand with Vulkan."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.failed = False
        self.gpu_name = None
        self._model = None
        self._load_error = None
        self._ready = False
        self._size = None
        self._resources = []          # (destroy_fn, handle) in creation order
        self._unknown_morphs = set()
        self._t0 = time.monotonic()
        self.wire_supported = False  # pose morph names the GLB lacks (each logged once)
        self.zoom = 1.0               # camera zoom: 1.0 = whole model fits, >1 narrows the field of view
        self.pan = (0.0, 0.0)         # image shift in screen units (x right, y down; 1 = half the view)
        self._target = []             # per-size render target resources
        self.device = None
        self.instance = None
        self.keep_cpu = False         # keep the CPU copies after upload, so suspend() + render() can re-upload
        if not os.path.isfile(path):
            self.failed = True
            _log(f"ERROR: model file not found: {path} (Column 3 stays empty)")
            return
        self._thread = threading.Thread(target=self._load, daemon=True)
        self._thread.start()

    def _load(self) -> None:
        try:
            self._model = GlbModel(self.path)
        except Exception as exc:  # reported on the GUI thread
            self._load_error = exc

    # ------------------------------------------------------------------ public

    def render(self, width: int, height: int, pose=None, mode: str = "textured"):
        """Render a premultiplied QImage. Without a pose, renders only when the size changed (else None).

        pose: {"bones": {name: (pitch, yaw, roll)}, "morphs": {name: weight}, "yaw": rad, "pitch": rad}
        mode: "textured" (PBR) or "wire" (bright blue wireframe, hidden lines removed)
        """
        if self.failed or width < 8 or height < 8:
            return None
        if not self._ready:
            if self._load_error is not None:
                self.failed = True
                _log(f"ERROR: could not load {self.path}: {self._load_error!r}")
                return None
            if self._model is None:
                return None                      # still loading
            try:
                self._init_vulkan()
                self._ready = True
                try:
                    from . import meshy_visemes
                    meshy_visemes.set_targets(self._model.target_names)
                except Exception as exc:
                    _log(f"WARNING: viseme solver not told the GLB shapes: {exc!r}")
                _log(f"Vulkan renderer ready on {self.gpu_name}: {self._model.vertex_count} vertices, "
                     f"{self._model.index_count // 3} triangles, {len(self._model.target_names)} morph targets, "
                     f"MSAA x{self.samples}, anisotropy {self.aniso:.0f}, skin SSS {self._model.skin_sss:.2f} "
                     f"from {self.path}")
            except Exception as exc:
                self.failed = True
                _log(f"ERROR: Vulkan init failed: {exc!r} (Column 3 stays empty)")
                self.close()
                return None
        if pose is None and self._size == (width, height):
            return None
        try:
            if self._size != (width, height):
                self._create_target(width, height)
            if mode == "wire" and not self.wire_supported:
                mode = "textured"
            return self._draw(pose or {}, mode)
        except Exception as exc:
            self.failed = True
            _log(f"ERROR: Vulkan render failed: {exc!r}")
            return None

    def close(self) -> None:
        if self.device is not None:
            vk.vkDeviceWaitIdle(self.device)
            self._destroy_target()
            for destroy, handle in reversed(self._resources):
                destroy(self.device, handle, None)
            self._resources = []
            vk.vkDestroyDevice(self.device, None)
            self.device = None
        if self.instance is not None:
            vk.vkDestroyInstance(self.instance, None)
            self.instance = None

    def suspend(self) -> None:
        """Free everything on the GPU; the model stays loaded (keep_cpu), and the next render() re-uploads it."""
        if not self.keep_cpu:
            raise RuntimeError("suspend() needs keep_cpu = True before the first render")
        self.close()
        self._ready = False
        self._size = None
        self._target = []

    # ------------------------------------------------------------------ setup

    def _keep(self, destroy, handle):
        self._resources.append((destroy, handle))
        return handle

    def _init_vulkan(self) -> None:
        m = self._model
        app = vk.VkApplicationInfo(pApplicationName="vulkan-window-meshy", applicationVersion=1,
                                   pEngineName="none", engineVersion=1, apiVersion=vk.VK_API_VERSION_1_0)
        if sys.platform == "darwin":
            # macOS runs Vulkan through MoltenVK, a "portability" driver: the loader lists it only when the
            # instance asks for portability enumeration (without it: VK_ERROR_INCOMPATIBLE_DRIVER)
            self.instance = vk.vkCreateInstance(vk.VkInstanceCreateInfo(
                pApplicationInfo=app, flags=vk.VK_INSTANCE_CREATE_ENUMERATE_PORTABILITY_BIT_KHR,
                ppEnabledExtensionNames=["VK_KHR_portability_enumeration",
                                         "VK_KHR_get_physical_device_properties2"]), None)
        else:
            self.instance = vk.vkCreateInstance(vk.VkInstanceCreateInfo(pApplicationInfo=app), None)

        rank = {vk.VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU: 0, vk.VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU: 1}
        best = None
        for gpu in vk.vkEnumeratePhysicalDevices(self.instance):
            props = vk.vkGetPhysicalDeviceProperties(gpu)
            for qi, fam in enumerate(vk.vkGetPhysicalDeviceQueueFamilyProperties(gpu)):
                if fam.queueFlags & vk.VK_QUEUE_GRAPHICS_BIT:
                    cand = (rank.get(props.deviceType, 2), gpu, qi, props.deviceName)
                    if best is None or cand[0] < best[0]:
                        best = cand
                    break
        if best is None:
            raise RuntimeError("no Vulkan device with a graphics queue")
        _, self.gpu, qfam, self.gpu_name = best
        self.mem_props = vk.vkGetPhysicalDeviceMemoryProperties(self.gpu)

        qinfo = vk.VkDeviceQueueCreateInfo(queueFamilyIndex=qfam, queueCount=1, pQueuePriorities=[1.0])
        feats = vk.vkGetPhysicalDeviceFeatures(self.gpu)
        self.wire_supported = bool(feats.fillModeNonSolid)
        if not self.wire_supported:
            _log("WARNING: GPU lacks fillModeNonSolid; wireframe mode unavailable")
        limits = vk.vkGetPhysicalDeviceProperties(self.gpu).limits
        if limits.maxImageDimension2D == 0:
            # the Python binding returns all-zero limits from vkGetPhysicalDeviceProperties on macOS/MoltenVK;
            # the ...Properties2 query fills them correctly
            props2 = vk.VkPhysicalDeviceProperties2()
            vk.vkGetInstanceProcAddr(self.instance, "vkGetPhysicalDeviceProperties2KHR")(self.gpu, props2)
            limits = props2.properties.limits
        self.aniso = min(MAX_ANISOTROPY, float(limits.maxSamplerAnisotropy)) if feats.samplerAnisotropy else 1.0
        want = {4: vk.VK_SAMPLE_COUNT_4_BIT, 2: vk.VK_SAMPLE_COUNT_2_BIT}.get(MSAA_SAMPLES, vk.VK_SAMPLE_COUNT_1_BIT)
        both = limits.framebufferColorSampleCounts & limits.framebufferDepthSampleCounts
        self.samples = want if both & want else vk.VK_SAMPLE_COUNT_1_BIT
        enabled = vk.VkPhysicalDeviceFeatures(fillModeNonSolid=vk.VK_TRUE if self.wire_supported else vk.VK_FALSE,
                                              samplerAnisotropy=vk.VK_TRUE if self.aniso > 1.0 else vk.VK_FALSE)
        dev_ext = [e.extensionName for e in vk.vkEnumerateDeviceExtensionProperties(self.gpu, None)]
        if "VK_KHR_portability_subset" in dev_ext:       # required on MoltenVK whenever the device offers it
            self.device = vk.vkCreateDevice(self.gpu, vk.VkDeviceCreateInfo(
                queueCreateInfoCount=1, pQueueCreateInfos=[qinfo], pEnabledFeatures=enabled,
                ppEnabledExtensionNames=["VK_KHR_portability_subset"]), None)
        else:
            self.device = vk.vkCreateDevice(self.gpu, vk.VkDeviceCreateInfo(
                queueCreateInfoCount=1, pQueueCreateInfos=[qinfo], pEnabledFeatures=enabled), None)
        self.queue = vk.vkGetDeviceQueue(self.device, qfam, 0)
        d = self.device
        self.pool = self._keep(vk.vkDestroyCommandPool, vk.vkCreateCommandPool(d, vk.VkCommandPoolCreateInfo(
            flags=vk.VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, queueFamilyIndex=qfam), None))
        self.cmd = vk.vkAllocateCommandBuffers(d, vk.VkCommandBufferAllocateInfo(
            commandPool=self.pool, level=vk.VK_COMMAND_BUFFER_LEVEL_PRIMARY, commandBufferCount=1))[0]
        self.fence = self._keep(vk.vkDestroyFence, vk.vkCreateFence(d, vk.VkFenceCreateInfo(), None))

        host = vk.VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | vk.VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
        self.vbuf = self._buffer_device_local(m.vertices, vk.VK_BUFFER_USAGE_VERTEX_BUFFER_BIT
                                              | vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)   # wireframe 2 reads it by id
        self.vbuf_size = len(m.vertices)
        self._wire_streams(m)
        self.ibuf = self._buffer_device_local(m.indices, vk.VK_BUFFER_USAGE_INDEX_BUFFER_BIT)
        self.ubuf, self.umem = self._buffer(UBO_SIZE, vk.VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT, host)
        self.mbuf = self._buffer_device_local(m.morph_deltas, vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)
        self.morph_size = len(m.morph_deltas)
        if not self.keep_cpu:
            m.morph_deltas = None

        self.sampler = self._keep(vk.vkDestroySampler, vk.vkCreateSampler(d, vk.VkSamplerCreateInfo(
            magFilter=vk.VK_FILTER_LINEAR, minFilter=vk.VK_FILTER_LINEAR, mipmapMode=vk.VK_SAMPLER_MIPMAP_MODE_LINEAR,
            addressModeU=vk.VK_SAMPLER_ADDRESS_MODE_REPEAT, addressModeV=vk.VK_SAMPLER_ADDRESS_MODE_REPEAT,
            addressModeW=vk.VK_SAMPLER_ADDRESS_MODE_REPEAT, mipLodBias=0.0,
            anisotropyEnable=vk.VK_TRUE if self.aniso > 1.0 else vk.VK_FALSE,
            maxAnisotropy=self.aniso, compareEnable=vk.VK_FALSE, compareOp=vk.VK_COMPARE_OP_ALWAYS, minLod=0.0,
            maxLod=16.0, borderColor=vk.VK_BORDER_COLOR_INT_OPAQUE_BLACK, unnormalizedCoordinates=vk.VK_FALSE), None))
        views = {name: self._texture(mips, srgb) for name, (mips, srgb) in m.textures.items()}
        if not self.keep_cpu:
            m.textures = None                               # free the CPU copies

        bindings = [vk.VkDescriptorSetLayoutBinding(binding=0, descriptorType=vk.VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,
                                                    descriptorCount=1, stageFlags=vk.VK_SHADER_STAGE_VERTEX_BIT | vk.VK_SHADER_STAGE_FRAGMENT_BIT)]
        bindings += [vk.VkDescriptorSetLayoutBinding(binding=b, descriptorType=vk.VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                                                     descriptorCount=1, stageFlags=vk.VK_SHADER_STAGE_FRAGMENT_BIT) for b in (1, 2, 3, 4)]
        bindings += [vk.VkDescriptorSetLayoutBinding(binding=b, descriptorType=vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
                                                     descriptorCount=1, stageFlags=vk.VK_SHADER_STAGE_VERTEX_BIT) for b in (5, 6)]
        self.set_layout = self._keep(vk.vkDestroyDescriptorSetLayout, vk.vkCreateDescriptorSetLayout(
            d, vk.VkDescriptorSetLayoutCreateInfo(bindingCount=len(bindings), pBindings=bindings), None))
        self.dpool = self._keep(vk.vkDestroyDescriptorPool, vk.vkCreateDescriptorPool(d, vk.VkDescriptorPoolCreateInfo(
            maxSets=1, poolSizeCount=3, pPoolSizes=[
                vk.VkDescriptorPoolSize(type=vk.VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, descriptorCount=1),
                vk.VkDescriptorPoolSize(type=vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, descriptorCount=2),
                vk.VkDescriptorPoolSize(type=vk.VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, descriptorCount=4)]), None))
        self.dset = vk.vkAllocateDescriptorSets(d, vk.VkDescriptorSetAllocateInfo(
            descriptorPool=self.dpool, descriptorSetCount=1, pSetLayouts=[self.set_layout]))[0]
        writes = [vk.VkWriteDescriptorSet(dstSet=self.dset, dstBinding=0, descriptorCount=1,
                                          descriptorType=vk.VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,
                                          pBufferInfo=[vk.VkDescriptorBufferInfo(buffer=self.ubuf, offset=0, range=UBO_SIZE)])]
        for b, name in ((1, "base"), (2, "mr"), (3, "normal"), (4, "emissive")):
            writes.append(vk.VkWriteDescriptorSet(dstSet=self.dset, dstBinding=b, descriptorCount=1,
                                                  descriptorType=vk.VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                                                  pImageInfo=[vk.VkDescriptorImageInfo(sampler=self.sampler, imageView=views[name],
                                                                                       imageLayout=vk.VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL)]))
        writes.append(vk.VkWriteDescriptorSet(dstSet=self.dset, dstBinding=5, descriptorCount=1,
                                              descriptorType=vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
                                              pBufferInfo=[vk.VkDescriptorBufferInfo(buffer=self.mbuf, offset=0, range=self.morph_size)]))
        writes.append(vk.VkWriteDescriptorSet(dstSet=self.dset, dstBinding=6, descriptorCount=1,
                                              descriptorType=vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
                                              pBufferInfo=[vk.VkDescriptorBufferInfo(buffer=self.vbuf, offset=0, range=self.vbuf_size)]))
        vk.vkUpdateDescriptorSets(d, len(writes), writes, 0, None)

        self.depth_format = vk.VK_FORMAT_D32_SFLOAT
        self.render_pass = self._keep(vk.vkDestroyRenderPass, self._make_render_pass())
        self.pipe_layout = self._keep(vk.vkDestroyPipelineLayout, vk.vkCreatePipelineLayout(
            d, vk.VkPipelineLayoutCreateInfo(setLayoutCount=1, pSetLayouts=[self.set_layout]), None))
        self.pipeline = self._keep(vk.vkDestroyPipeline, self._make_pipeline())
        if self.wire_supported:
            # Wireframe: pre-pass (depth pushed slightly back, eyes filled solid blue), then lines
            # that pass where visible.
            self.depth_pipeline = self._keep(vk.vkDestroyPipeline, self._make_pipeline(
                frag_name="meshy_wire_fill.frag", depth_bias=(1.5, 1.5)))
            self.wire_pipeline = self._keep(vk.vkDestroyPipeline, self._make_pipeline(
                frag_name="meshy_wire.frag", polygon=vk.VK_POLYGON_MODE_LINE, depth_write=False,
                compare=vk.VK_COMPARE_OP_LESS_OR_EQUAL))
        if self.wire_fill_n:
            # Wireframe 2: the wire mesh's own triangles (eyes, brows, depth), then its edges as a circuit
            self.wire2_fill_pipeline = self._keep(vk.vkDestroyPipeline, self._make_pipeline(
                frag_name="meshy_wire2_fill.frag", vert_name="meshy_wire2.vert", stream=True, depth_bias=(1.5, 1.5)))
            self.wire2_line_pipeline = self._keep(vk.vkDestroyPipeline, self._make_pipeline(
                frag_name="meshy_wire2.frag", vert_name="meshy_wire2.vert", stream=True, depth_write=False,
                compare=vk.VK_COMPARE_OP_LESS_OR_EQUAL, topology=vk.VK_PRIMITIVE_TOPOLOGY_LINE_LIST))

    def _memory_type(self, bits, props):
        for i in range(self.mem_props.memoryTypeCount):
            if bits & (1 << i) and (self.mem_props.memoryTypes[i].propertyFlags & props) == props:
                return i
        raise RuntimeError("no suitable Vulkan memory type")

    def _buffer(self, size, usage, props, keep=True):
        d = self.device
        buf = vk.vkCreateBuffer(d, vk.VkBufferCreateInfo(size=size, usage=usage, sharingMode=vk.VK_SHARING_MODE_EXCLUSIVE), None)
        req = vk.vkGetBufferMemoryRequirements(d, buf)
        mem = vk.vkAllocateMemory(d, vk.VkMemoryAllocateInfo(allocationSize=req.size,
                                                             memoryTypeIndex=self._memory_type(req.memoryTypeBits, props)), None)
        vk.vkBindBufferMemory(d, buf, mem, 0)
        if keep:
            self._keep(vk.vkFreeMemory, mem)
            self._keep(vk.vkDestroyBuffer, buf)
        return buf, mem

    def _buffer_device_local(self, data: bytes, usage):
        """Upload through a staging buffer into DEVICE_LOCAL memory (vertex fetch / SSBO speed)."""
        host = vk.VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | vk.VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
        sbuf, smem = self._buffer(len(data), vk.VK_BUFFER_USAGE_TRANSFER_SRC_BIT, host, keep=False)
        ptr = vk.vkMapMemory(self.device, smem, 0, len(data), 0)
        vk.ffi.memmove(ptr, data, len(data))
        vk.vkUnmapMemory(self.device, smem)
        buf, _ = self._buffer(len(data), usage | vk.VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                              vk.VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)
        vk.vkBeginCommandBuffer(self.cmd, vk.VkCommandBufferBeginInfo(flags=vk.VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT))
        vk.vkCmdCopyBuffer(self.cmd, sbuf, buf, 1, [vk.VkBufferCopy(srcOffset=0, dstOffset=0, size=len(data))])
        vk.vkEndCommandBuffer(self.cmd)
        self._submit_and_wait()
        vk.vkDestroyBuffer(self.device, sbuf, None)
        vk.vkFreeMemory(self.device, smem, None)
        return buf

    def _buffer_with_data(self, data: bytes, usage):
        host = vk.VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | vk.VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
        buf, mem = self._buffer(len(data), usage, host)
        ptr = vk.vkMapMemory(self.device, mem, 0, len(data), 0)
        vk.ffi.memmove(ptr, data, len(data))
        vk.vkUnmapMemory(self.device, mem)
        return buf

    def _image(self, w, h, fmt, usage, mips=1, aspect=vk.VK_IMAGE_ASPECT_COLOR_BIT, keep=True,
               samples=vk.VK_SAMPLE_COUNT_1_BIT):
        d = self.device
        img = vk.vkCreateImage(d, vk.VkImageCreateInfo(
            imageType=vk.VK_IMAGE_TYPE_2D, format=fmt, extent=vk.VkExtent3D(width=w, height=h, depth=1),
            mipLevels=mips, arrayLayers=1, samples=samples, tiling=vk.VK_IMAGE_TILING_OPTIMAL,
            usage=usage, sharingMode=vk.VK_SHARING_MODE_EXCLUSIVE, initialLayout=vk.VK_IMAGE_LAYOUT_UNDEFINED), None)
        req = vk.vkGetImageMemoryRequirements(d, img)
        mem = vk.vkAllocateMemory(d, vk.VkMemoryAllocateInfo(
            allocationSize=req.size,
            memoryTypeIndex=self._memory_type(req.memoryTypeBits, vk.VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)), None)
        vk.vkBindImageMemory(d, img, mem, 0)
        view = vk.vkCreateImageView(d, vk.VkImageViewCreateInfo(
            image=img, viewType=vk.VK_IMAGE_VIEW_TYPE_2D, format=fmt,
            subresourceRange=vk.VkImageSubresourceRange(aspectMask=aspect, baseMipLevel=0, levelCount=mips,
                                                        baseArrayLayer=0, layerCount=1)), None)
        handles = [(vk.vkFreeMemory, mem), (vk.vkDestroyImage, img), (vk.vkDestroyImageView, view)]
        if keep:
            self._resources.extend(handles)
        return img, view, handles

    def _barrier(self, cmd, img, old, new, src_access, dst_access, src_stage, dst_stage, mips=1):
        vk.vkCmdPipelineBarrier(cmd, src_stage, dst_stage, 0, 0, None, 0, None, 1, [vk.VkImageMemoryBarrier(
            srcAccessMask=src_access, dstAccessMask=dst_access, oldLayout=old, newLayout=new,
            srcQueueFamilyIndex=vk.VK_QUEUE_FAMILY_IGNORED, dstQueueFamilyIndex=vk.VK_QUEUE_FAMILY_IGNORED, image=img,
            subresourceRange=vk.VkImageSubresourceRange(aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, baseMipLevel=0,
                                                        levelCount=mips, baseArrayLayer=0, layerCount=1))])

    def _submit_and_wait(self):
        vk.vkQueueSubmit(self.queue, 1, [vk.VkSubmitInfo(commandBufferCount=1, pCommandBuffers=[self.cmd])], self.fence)
        vk.vkWaitForFences(self.device, 1, [self.fence], vk.VK_TRUE, 10_000_000_000)
        vk.vkResetFences(self.device, 1, [self.fence])

    def _texture(self, mips, srgb):
        wide = mips[0].format() == QImage.Format.Format_RGBA64
        if wide:
            assert not srgb, "16-bit maps are linear data"
            fmt, bpp = vk.VK_FORMAT_R16G16B16A16_UNORM, 8
        else:
            fmt, bpp = (vk.VK_FORMAT_R8G8B8A8_SRGB if srgb else vk.VK_FORMAT_R8G8B8A8_UNORM), 4
        levels = len(mips)
        img, view, _ = self._image(mips[0].width(), mips[0].height(), fmt,
                                   vk.VK_IMAGE_USAGE_TRANSFER_DST_BIT | vk.VK_IMAGE_USAGE_SAMPLED_BIT, mips=levels)
        blobs = [bytes(m.constBits())[: m.width() * m.height() * bpp] for m in mips]
        total = sum(len(b) for b in blobs)
        host = vk.VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | vk.VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
        sbuf, smem = self._buffer(total, vk.VK_BUFFER_USAGE_TRANSFER_SRC_BIT, host, keep=False)
        ptr = vk.vkMapMemory(self.device, smem, 0, total, 0)
        regions, offset = [], 0
        for level, (m, blob) in enumerate(zip(mips, blobs)):
            ptr[offset:offset + len(blob)] = blob
            regions.append(vk.VkBufferImageCopy(
                bufferOffset=offset, bufferRowLength=0, bufferImageHeight=0,
                imageSubresource=vk.VkImageSubresourceLayers(aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, mipLevel=level,
                                                             baseArrayLayer=0, layerCount=1),
                imageOffset=vk.VkOffset3D(x=0, y=0, z=0), imageExtent=vk.VkExtent3D(width=m.width(), height=m.height(), depth=1)))
            offset += len(blob)
        vk.vkUnmapMemory(self.device, smem)
        cmd = self.cmd
        vk.vkBeginCommandBuffer(cmd, vk.VkCommandBufferBeginInfo(flags=vk.VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT))
        self._barrier(cmd, img, vk.VK_IMAGE_LAYOUT_UNDEFINED, vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 0,
                      vk.VK_ACCESS_TRANSFER_WRITE_BIT, vk.VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, vk.VK_PIPELINE_STAGE_TRANSFER_BIT, levels)
        vk.vkCmdCopyBufferToImage(cmd, sbuf, img, vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, len(regions), regions)
        self._barrier(cmd, img, vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, vk.VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                      vk.VK_ACCESS_TRANSFER_WRITE_BIT, vk.VK_ACCESS_SHADER_READ_BIT, vk.VK_PIPELINE_STAGE_TRANSFER_BIT,
                      vk.VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, levels)
        vk.vkEndCommandBuffer(cmd)
        self._submit_and_wait()
        vk.vkDestroyBuffer(self.device, sbuf, None)
        vk.vkFreeMemory(self.device, smem, None)
        return view

    def _wire_streams(self, m):
        """Wireframe 2 vertex streams from m.wire_tris / m.wire_region (set by facekit); none: old wireframe."""
        self.wire_fill_n = self.wire_line_n = 0
        tris = getattr(m, "wire_tris", None)
        if tris is None or len(tris) == 0:
            return
        reg = np.asarray(getattr(m, "wire_region", None) if getattr(m, "wire_region", None) is not None
                         else np.zeros(m.vertex_count, np.uint8), np.uint32)
        P = np.frombuffer(m.vertices, np.float32).reshape(-1, VERTEX_STRIDE // 4)[:, :3]
        tris = np.asarray(tris, np.uint32)
        ft = getattr(m, "wire_fill", None)                 # fill triangles (default: the wire mesh's own)
        ft = tris if ft is None else np.asarray(ft, np.uint32)
        r = reg[ft]
        two = lambda bit: ((r & bit) > 0).sum(1) >= 2       # a triangle is eyeball/brow when 2 of its 3 corners are
        tri_flags = np.where(two(1), 1, 0) | np.where(two(2), 2, 0) | ((r[:, 0] | r[:, 1] | r[:, 2]) & 4)
        fill = np.zeros(ft.size, WIRE_STREAM)
        fill["src"] = ft.ravel()
        fill["flags"] = np.repeat(tri_flags.astype(np.uint32), 3)
        e = np.unique(np.sort(np.r_[tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]], axis=1), axis=0)
        # circuit: some wires carry a data particle, in a random direction; every particle bound for the same
        # junction arrives there at the same moment (the junction's own phase), so they collide and flash
        rng = np.random.default_rng(7)
        live = rng.random(len(e)) < 0.22
        rev = rng.random(len(e)) < 0.5
        target = np.where(rev, e[:, 0], e[:, 1])
        phase = ((target.astype(np.uint64) * np.uint64(2654435761)) % np.uint64(1 << 32)).astype(np.float64) / 2.0 ** 32
        length = np.linalg.norm(P[e[:, 0]] - P[e[:, 1]], axis=1).astype(np.float32)
        line = np.zeros(e.size, WIRE_STREAM)
        line["src"] = e.ravel()
        flags = ((reg[e[:, 0]] | reg[e[:, 1]]) & 5) | (reg[e[:, 0]] & reg[e[:, 1]] & 2) | np.where(rev, 8, 0) | np.where(live, 16, 0)
        line["flags"] = np.repeat(flags.astype(np.uint32), 2)
        line["edge"][0::2, 0], line["edge"][1::2, 0] = 0.0, 1.0
        line["edge"][:, 1] = np.repeat(phase.astype(np.float32), 2)
        line["edge"][:, 2] = np.repeat(length, 2)
        self.wfill = self._buffer_device_local(fill.tobytes(), vk.VK_BUFFER_USAGE_VERTEX_BUFFER_BIT)
        self.wline = self._buffer_device_local(line.tobytes(), vk.VK_BUFFER_USAGE_VERTEX_BUFFER_BIT)
        self.wire_fill_n, self.wire_line_n = int(fill.size), int(line.size)
        if not self.keep_cpu:
            m.wire_tris = m.wire_fill = None
        _log(f"wireframe: {len(tris)} triangles ({len(ft)} filled), {len(e)} wires, {int((reg & 1).astype(bool).sum())} eyeball / "
             f"{int((reg & 2).astype(bool).sum())} brow vertices")

    @staticmethod
    def _eye_block(m, morphs, joints):
        """The wireframe eyes (facekit.wire.eye_shapes) for the shader: per eye its frame, lid polynomials,
        blink weights and the cornea, which follows the eyeball's gaze joint when the head has one."""
        out = np.zeros((4, EYE_VEC4, 4), np.float32)
        shapes = [(i, e) for i, e in enumerate((getattr(m, "wire_eyes", None) or [])[:2])]
        shapes += [(2 + i, e) for i, e in enumerate((getattr(m, "wire_brows", None) or [])[:2])]
        for i, e in shapes:
            out[i, 0] = (*e["o"], e["hw"])
            out[i, 1] = (*e["ex"], e["zmin"])
            out[i, 2] = (*e["ey"], e["zmax"])
            blink = float(np.clip(morphs.get(e["blink"], 0.0), 0.0, 1.0)) if e["blink"] else 0.0
            mid = float(morphs.get(e["mid"], 0.0)) if e["mid"] else 0.0
            flat = np.r_[np.asarray(e["polys"], np.float32).ravel(), blink, mid, 1.0]   # 25 + 3 floats
            out[i, 3:10] = flat.reshape(7, 4)
            cx, cy, rc = e["cornea"]
            if e["ball"] is not None and e["slot"] is not None:
                c, r = e["ball"]
                g = np.linalg.inv(joints[0]) @ joints[e["slot"]]          # the eye's rotation in the head
                p = (g @ np.r_[c + e["en"] * r, 1.0])[:3] - e["o"]
                cx, cy = float(p @ e["ex"]), float(p @ e["ey"])
            out[i, 10] = (cx, cy, rc, e.get("rim_z", e["zmin"]))
        if any(e["ball"] is not None for _, e in shapes):
            out[0, 11, 0] = 1.0                 # eyeball heads: the head frame comes from the skinning
        return out.tobytes()

    def _make_render_pass(self):
        msaa = self.samples != vk.VK_SAMPLE_COUNT_1_BIT
        color = vk.VkAttachmentDescription(
            format=vk.VK_FORMAT_R8G8B8A8_UNORM, samples=self.samples,
            loadOp=vk.VK_ATTACHMENT_LOAD_OP_CLEAR,
            storeOp=vk.VK_ATTACHMENT_STORE_OP_DONT_CARE if msaa else vk.VK_ATTACHMENT_STORE_OP_STORE,
            stencilLoadOp=vk.VK_ATTACHMENT_LOAD_OP_DONT_CARE, stencilStoreOp=vk.VK_ATTACHMENT_STORE_OP_DONT_CARE,
            initialLayout=vk.VK_IMAGE_LAYOUT_UNDEFINED,
            finalLayout=vk.VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL if msaa else vk.VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL)
        resolve = vk.VkAttachmentDescription(
            format=vk.VK_FORMAT_R8G8B8A8_UNORM, samples=vk.VK_SAMPLE_COUNT_1_BIT,
            loadOp=vk.VK_ATTACHMENT_LOAD_OP_DONT_CARE, storeOp=vk.VK_ATTACHMENT_STORE_OP_STORE,
            stencilLoadOp=vk.VK_ATTACHMENT_LOAD_OP_DONT_CARE, stencilStoreOp=vk.VK_ATTACHMENT_STORE_OP_DONT_CARE,
            initialLayout=vk.VK_IMAGE_LAYOUT_UNDEFINED, finalLayout=vk.VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL)
        depth = vk.VkAttachmentDescription(
            format=self.depth_format, samples=self.samples,
            loadOp=vk.VK_ATTACHMENT_LOAD_OP_CLEAR, storeOp=vk.VK_ATTACHMENT_STORE_OP_DONT_CARE,
            stencilLoadOp=vk.VK_ATTACHMENT_LOAD_OP_DONT_CARE, stencilStoreOp=vk.VK_ATTACHMENT_STORE_OP_DONT_CARE,
            initialLayout=vk.VK_IMAGE_LAYOUT_UNDEFINED, finalLayout=vk.VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL)
        subpass = vk.VkSubpassDescription(
            pipelineBindPoint=vk.VK_PIPELINE_BIND_POINT_GRAPHICS, colorAttachmentCount=1,
            pColorAttachments=[vk.VkAttachmentReference(attachment=0, layout=vk.VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL)],
            pDepthStencilAttachment=vk.VkAttachmentReference(attachment=1, layout=vk.VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL),
            pResolveAttachments=[vk.VkAttachmentReference(attachment=2, layout=vk.VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL)]
            if msaa else None)
        deps = [
            vk.VkSubpassDependency(srcSubpass=vk.VK_SUBPASS_EXTERNAL, dstSubpass=0,
                                   srcStageMask=vk.VK_PIPELINE_STAGE_TRANSFER_BIT,
                                   dstStageMask=vk.VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT | vk.VK_PIPELINE_STAGE_EARLY_FRAGMENT_TESTS_BIT,
                                   srcAccessMask=vk.VK_ACCESS_TRANSFER_READ_BIT,
                                   dstAccessMask=vk.VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT | vk.VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT),
            vk.VkSubpassDependency(srcSubpass=0, dstSubpass=vk.VK_SUBPASS_EXTERNAL,
                                   srcStageMask=vk.VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
                                   dstStageMask=vk.VK_PIPELINE_STAGE_TRANSFER_BIT,
                                   srcAccessMask=vk.VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
                                   dstAccessMask=vk.VK_ACCESS_TRANSFER_READ_BIT),
        ]
        return vk.vkCreateRenderPass(self.device, vk.VkRenderPassCreateInfo(
            attachmentCount=3 if msaa else 2, pAttachments=[color, depth, resolve] if msaa else [color, depth],
            subpassCount=1, pSubpasses=[subpass],
            dependencyCount=len(deps), pDependencies=deps), None)

    def _shader(self, name):
        src = os.path.join(SHADER_DIR, name)
        spv = src + ".spv"
        if not os.path.isfile(spv) or os.path.getmtime(spv) < os.path.getmtime(src):
            subprocess.run(["glslc", src, "-o", spv], check=True)
        code = open(spv, "rb").read()
        return vk.vkCreateShaderModule(self.device, vk.VkShaderModuleCreateInfo(codeSize=len(code), pCode=code), None)

    def _make_pipeline(self, frag_name="meshy_model.frag", polygon=vk.VK_POLYGON_MODE_FILL, color_write=0xF,
                       depth_write=True, compare=vk.VK_COMPARE_OP_LESS, depth_bias=None, vert_name="meshy_model.vert",
                       stream=False, topology=vk.VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST):
        d = self.device
        vert, frag = self._shader(vert_name), self._shader(frag_name)
        stages = [vk.VkPipelineShaderStageCreateInfo(stage=vk.VK_SHADER_STAGE_VERTEX_BIT, module=vert, pName="main"),
                  vk.VkPipelineShaderStageCreateInfo(stage=vk.VK_SHADER_STAGE_FRAGMENT_BIT, module=frag, pName="main")]
        attrs = [vk.VkVertexInputAttributeDescription(location=loc, binding=0, format=fmt, offset=off) for loc, fmt, off in (
            (0, vk.VK_FORMAT_R32G32B32_SFLOAT, 0), (1, vk.VK_FORMAT_R32G32B32_SFLOAT, 12), (2, vk.VK_FORMAT_R32G32_SFLOAT, 24),
            (3, vk.VK_FORMAT_R32G32B32A32_UINT, 32), (4, vk.VK_FORMAT_R32G32B32A32_SFLOAT, 48),
            (5, vk.VK_FORMAT_R32G32B32A32_SFLOAT, 64))]
        stride = VERTEX_STRIDE
        if stream:                                          # wireframe 2: (head vertex id, flags, edge)
            attrs = [vk.VkVertexInputAttributeDescription(location=loc, binding=0, format=fmt, offset=off) for loc, fmt, off in (
                (0, vk.VK_FORMAT_R32_UINT, 0), (1, vk.VK_FORMAT_R32_UINT, 4), (2, vk.VK_FORMAT_R32G32B32_SFLOAT, 8))]
            stride = WIRE_STREAM.itemsize
        info = vk.VkGraphicsPipelineCreateInfo(
            stageCount=2, pStages=stages,
            pVertexInputState=vk.VkPipelineVertexInputStateCreateInfo(
                vertexBindingDescriptionCount=1, pVertexBindingDescriptions=[vk.VkVertexInputBindingDescription(
                    binding=0, stride=stride, inputRate=vk.VK_VERTEX_INPUT_RATE_VERTEX)],
                vertexAttributeDescriptionCount=len(attrs), pVertexAttributeDescriptions=attrs),
            pInputAssemblyState=vk.VkPipelineInputAssemblyStateCreateInfo(topology=topology),
            pViewportState=vk.VkPipelineViewportStateCreateInfo(viewportCount=1, scissorCount=1),
            pRasterizationState=vk.VkPipelineRasterizationStateCreateInfo(
                polygonMode=polygon, cullMode=vk.VK_CULL_MODE_NONE,
                frontFace=vk.VK_FRONT_FACE_COUNTER_CLOCKWISE, lineWidth=1.0,
                depthBiasEnable=vk.VK_TRUE if depth_bias else vk.VK_FALSE,
                depthBiasConstantFactor=depth_bias[0] if depth_bias else 0.0,
                depthBiasSlopeFactor=depth_bias[1] if depth_bias else 0.0, depthBiasClamp=0.0),
            pMultisampleState=vk.VkPipelineMultisampleStateCreateInfo(rasterizationSamples=self.samples),
            pDepthStencilState=vk.VkPipelineDepthStencilStateCreateInfo(
                depthTestEnable=vk.VK_TRUE, depthWriteEnable=vk.VK_TRUE if depth_write else vk.VK_FALSE,
                depthCompareOp=compare),
            pColorBlendState=vk.VkPipelineColorBlendStateCreateInfo(attachmentCount=1, pAttachments=[
                vk.VkPipelineColorBlendAttachmentState(blendEnable=vk.VK_FALSE, colorWriteMask=color_write)]),
            pDynamicState=vk.VkPipelineDynamicStateCreateInfo(dynamicStateCount=2, pDynamicStates=[
                vk.VK_DYNAMIC_STATE_VIEWPORT, vk.VK_DYNAMIC_STATE_SCISSOR]),
            layout=self.pipe_layout, renderPass=self.render_pass, subpass=0)
        pipe = vk.vkCreateGraphicsPipelines(d, vk.VK_NULL_HANDLE, 1, [info], None)[0]
        vk.vkDestroyShaderModule(d, vert, None)
        vk.vkDestroyShaderModule(d, frag, None)
        return pipe

    # ------------------------------------------------------------- per size / frame

    def _destroy_target(self):
        if self.device is None:
            return
        for destroy, handle in reversed(self._target):
            if destroy is vk.vkUnmapMemory:
                destroy(self.device, handle)
            else:
                destroy(self.device, handle, None)
        self._target = []
        self._size = None

    def _create_target(self, w, h):
        vk.vkDeviceWaitIdle(self.device)
        self._destroy_target()
        msaa = self.samples != vk.VK_SAMPLE_COUNT_1_BIT
        color, cview, ch = self._image(w, h, vk.VK_FORMAT_R8G8B8A8_UNORM,
                                       vk.VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | vk.VK_IMAGE_USAGE_TRANSFER_SRC_BIT, keep=False)
        _, dview, dh = self._image(w, h, self.depth_format, vk.VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT,
                                   aspect=vk.VK_IMAGE_ASPECT_DEPTH_BIT, keep=False, samples=self.samples)
        views = [cview, dview]
        if msaa:                      # multisampled colour; `color` (1 sample) becomes the resolve target
            _, mview, mh = self._image(w, h, vk.VK_FORMAT_R8G8B8A8_UNORM, vk.VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT,
                                       keep=False, samples=self.samples)
            views = [mview, dview, cview]
            dh = dh + mh
        fb = vk.vkCreateFramebuffer(self.device, vk.VkFramebufferCreateInfo(
            renderPass=self.render_pass, attachmentCount=len(views), pAttachments=views, width=w, height=h, layers=1), None)
        host = vk.VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | vk.VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
        rbuf, rmem = self._buffer(w * h * 4, vk.VK_BUFFER_USAGE_TRANSFER_DST_BIT, host, keep=False)
        self._readback = vk.vkMapMemory(self.device, rmem, 0, w * h * 4, 0)
        self._target = ch + dh + [(vk.vkDestroyFramebuffer, fb), (vk.vkFreeMemory, rmem),
                                  (vk.vkDestroyBuffer, rbuf), (vk.vkUnmapMemory, rmem)]
        self._color, self._fb, self._rbuf = color, fb, rbuf
        self._size = (w, h)

    def _write_ubo(self, w, h, pose):
        m = self._model
        lo, hi = m.bounds_min, m.bounds_max
        centre = (lo + hi) / 2.0
        half = (hi - lo) / 2.0 * FIT_MARGIN
        aspect = w / h
        t = math.tan(FOV_Y / 2.0)
        dist = max(half[1] / t, half[0] / (t * aspect)) + half[2]
        eye = centre + np.array([0.0, 0.0, dist])          # glTF: model faces +Z, Y up
        fwd = (centre - eye) / np.linalg.norm(centre - eye)
        right = np.cross(fwd, [0.0, 1.0, 0.0])
        right /= np.linalg.norm(right)
        up = np.cross(right, fwd)
        view = np.eye(4)
        view[0, :3], view[1, :3], view[2, :3] = right, up, -fwd
        view[:3, 3] = -view[:3, :3] @ eye
        near, far = max(0.01, dist - half[2] * 3), dist + half[2] * 3
        f = max(1.0, self.zoom) / t                         # zoom narrows the field of view (camera stays put)
        proj = np.array([[f / aspect, 0, 0, 0], [0, -f, 0, 0],          # Vulkan: y down, depth 0..1
                         [0, 0, far / (near - far), near * far / (near - far)], [0, 0, -1, 0]])
        proj[0, 2], proj[1, 2] = -self.pan[0], -self.pan[1]     # shift the image (zoom toward the pointer)
        c = m.centre
        to_c, from_c = np.eye(4), np.eye(4)
        to_c[:3, 3], from_c[:3, 3] = c, -c
        model_rot = to_c @ euler_matrix(pose.get("pitch", 0.0), pose.get("yaw", 0.0), 0.0) @ from_c
        joints = m.posed_joints(pose.get("bones", {}), model_rot)
        blob = b"".join(mat.T.astype(np.float32).tobytes() for mat in [view, proj, *joints])
        blob += np.array([*eye, 1.0], np.float32).tobytes()
        blob += np.array(m.base_color_factor, np.float32).tobytes()
        blob += np.array([*m.emissive_factor, m.skin_sss], np.float32).tobytes()       # w: skin SSS amount
        anim_t = (time.monotonic() - self._t0) % 1000.0          # mrn.w: animation clock (wireframe data flow)
        blob += np.array([m.metallic_factor, m.roughness_factor, m.normal_scale, anim_t], np.float32).tobytes()
        morphs = pose.get("morphs", {})
        for name in morphs:
            if name not in m.target_names and name not in self._unknown_morphs:
                self._unknown_morphs.add(name)
                _log(f"WARNING: morph '{name}' is not in the GLB (targets: {', '.join(m.target_names)}); ignored")
        weights = [float(morphs.get(name, 0.0)) for name in m.target_names] + [0.0] * MAX_MORPHS
        blob += np.array(weights[:MAX_MORPHS], np.float32).tobytes()
        # morphInfo.z: shading flags (bit 0: skin path), .w: skin F0 as float bits
        flags = 1 if m.skin_f0 > 0.0 else 0
        blob += np.array([m.vertex_count, len(m.target_names), flags, 0], np.uint32).tobytes()[:12]
        blob += np.array([m.skin_f0], np.float32).tobytes()
        blob += np.array([*m.centre, float(np.max(m.bounds_max - m.bounds_min)) / 2.0], np.float32).tobytes()
        blob += self._eye_block(m, morphs, joints)
        assert len(blob) == UBO_SIZE
        ptr = vk.vkMapMemory(self.device, self.umem, 0, UBO_SIZE, 0)
        vk.ffi.memmove(ptr, blob, UBO_SIZE)
        vk.vkUnmapMemory(self.device, self.umem)

    def _draw(self, pose, mode="textured") -> QImage:
        w, h = self._size
        self._write_ubo(w, h, pose)
        cmd = self.cmd
        vk.vkBeginCommandBuffer(cmd, vk.VkCommandBufferBeginInfo(flags=vk.VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT))
        clears = [vk.VkClearValue(color=vk.VkClearColorValue(float32=[0.0, 0.0, 0.0, 0.0])),
                  vk.VkClearValue(depthStencil=vk.VkClearDepthStencilValue(depth=1.0, stencil=0))]
        vk.vkCmdBeginRenderPass(cmd, vk.VkRenderPassBeginInfo(
            renderPass=self.render_pass, framebuffer=self._fb,
            renderArea=vk.VkRect2D(offset=vk.VkOffset2D(x=0, y=0), extent=vk.VkExtent2D(width=w, height=h)),
            clearValueCount=2, pClearValues=clears), vk.VK_SUBPASS_CONTENTS_INLINE)
        vk.vkCmdBindPipeline(cmd, vk.VK_PIPELINE_BIND_POINT_GRAPHICS,
                             self.depth_pipeline if mode == "wire" else self.pipeline)
        vk.vkCmdSetViewport(cmd, 0, 1, [vk.VkViewport(x=0, y=0, width=w, height=h, minDepth=0.0, maxDepth=1.0)])
        vk.vkCmdSetScissor(cmd, 0, 1, [vk.VkRect2D(offset=vk.VkOffset2D(x=0, y=0), extent=vk.VkExtent2D(width=w, height=h))])
        vk.vkCmdBindDescriptorSets(cmd, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.pipe_layout, 0, 1, [self.dset], 0, None)
        vk.vkCmdBindVertexBuffers(cmd, 0, 1, [self.vbuf], [0])
        vk.vkCmdBindIndexBuffer(cmd, self.ibuf, 0, self._model.index_type)
        if mode == "wire" and self.wire_fill_n:
            vk.vkCmdBindPipeline(cmd, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.wire2_fill_pipeline)
            vk.vkCmdBindVertexBuffers(cmd, 0, 1, [self.wfill], [0])
            vk.vkCmdDraw(cmd, self.wire_fill_n, 1, 0, 0)
            vk.vkCmdBindPipeline(cmd, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.wire2_line_pipeline)
            vk.vkCmdBindVertexBuffers(cmd, 0, 1, [self.wline], [0])
            vk.vkCmdDraw(cmd, self.wire_line_n, 1, 0, 0)
        else:
            vk.vkCmdDrawIndexed(cmd, self._model.index_count, 1, 0, 0, 0)
            if mode == "wire":
                vk.vkCmdBindPipeline(cmd, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.wire_pipeline)
                vk.vkCmdDrawIndexed(cmd, self._model.index_count, 1, 0, 0, 0)
        vk.vkCmdEndRenderPass(cmd)
        vk.vkCmdCopyImageToBuffer(cmd, self._color, vk.VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, self._rbuf, 1, [vk.VkBufferImageCopy(
            bufferOffset=0, bufferRowLength=0, bufferImageHeight=0,
            imageSubresource=vk.VkImageSubresourceLayers(aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, mipLevel=0, baseArrayLayer=0, layerCount=1),
            imageOffset=vk.VkOffset3D(x=0, y=0, z=0), imageExtent=vk.VkExtent3D(width=w, height=h, depth=1))])
        vk.vkEndCommandBuffer(cmd)
        self._submit_and_wait()
        pixels = bytes(self._readback[: w * h * 4])
        return QImage(pixels, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
