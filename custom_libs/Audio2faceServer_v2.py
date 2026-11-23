#!/python/.venv/bin/python
"""
DeloresOS Audio2Face-3D v3.0 + Custom ARKit GLB Quad-Wireframe Pyro5 Server
- Solves 52 ARKit blendshape weights on GPU from NVIDIA Audio2Face-3D v3.0 (Claire frontalMask)
- Drives custom Blender-exported eve_arkit.glb morph targets directly in VRAM
- Renders two-pass hidden-line Fresnel cyan quad-boundary wireframe via Headless EGL 1.5
- Maintains 100% Pyro5 API parity + adds solve_arkit_weights() for lightweight local streaming
"""

import sys
import types

sys.modules["sounddevice"] = types.ModuleType("sounddevice")

import os
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ.setdefault("PYOPENGL_PLATFORM", "egl")

import argparse
import ctypes
import io
import json
import math
import queue
import struct
import subprocess
import threading
import time
import uuid
import cv2
import numpy as np
import soundfile as sf
import librosa
import torch
import onnxruntime as ort
from scipy.signal import resample_poly
from scipy.spatial import cKDTree
from OpenGL import EGL, GL
import Pyro5.api
import Pyro5

cv2.setNumThreads(int(os.environ.get("LP_CV2_THREADS", "4")))

try:
    from turbojpeg import TurboJPEG, TJPF_BGR
    _TURBO_JPEG = TurboJPEG()
except Exception:
    _TURBO_JPEG = None

Pyro5.config.SERIALIZER = "marshal"
Pyro5.config.SERVERTYPE = "thread"
Pyro5.config.DETAILED_TRACEBACK = True

A2F_EMOTIONS = [
    "amazement", "anger", "cheekiness", "disgust", "fear",
    "grief", "joy", "outofbreath", "pain", "sadness",
]

EMOTION_ALIASES = {
    "surprise": 0, "shocked": 0, "amazement": 0,
    "angry": 1, "frustrated": 1, "anger": 1,
    "contempt": 2, "sarcastic": 2, "cheekiness": 2,
    "disgust": 3,
    "fear": 4, "nervous": 4,
    "grief": 5,
    "happy": 6, "excited": 6, "cheerful": 6, "joy": 6,
    "breath": 7, "outofbreath": 7,
    "pain": 8,
    "sad": 9, "empathetic": 9, "sadness": 9,
    "neutral": -1, "calm": -1,
}

ARKIT_52 = [
    "eyeBlinkLeft", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft",
    "eyeLookUpLeft", "eyeSquintLeft", "eyeWideLeft",
    "eyeBlinkRight", "eyeLookDownRight", "eyeLookInRight", "eyeLookOutRight",
    "eyeLookUpRight", "eyeSquintRight", "eyeWideRight",
    "jawForward", "jawLeft", "jawRight", "jawOpen",
    "mouthClose", "mouthFunnel", "mouthPucker", "mouthLeft", "mouthRight",
    "mouthSmileLeft", "mouthSmileRight", "mouthFrownLeft", "mouthFrownRight",
    "mouthDimpleLeft", "mouthDimpleRight", "mouthStretchLeft", "mouthStretchRight",
    "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
    "mouthPressLeft", "mouthPressRight", "mouthLowerDownLeft", "mouthLowerDownRight",
    "mouthUpperUpLeft", "mouthUpperUpRight",
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight",
    "noseSneerLeft", "noseSneerRight",
    "tongueOut",
]

IDENTITIES = ["Claire", "James", "Mark"]
SKIN_VERTS = 24002
SKIN_FLOATS = SKIN_VERTS * 3

_VERT_SHADER = """#version 330 core
layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec3 a_norm;

uniform mat4 u_model;
uniform mat4 u_view;
uniform mat4 u_proj;

out vec3 v_world_pos;
out vec3 v_world_norm;

void main() {
    vec4 world = u_model * vec4(a_pos, 1.0);
    v_world_pos = world.xyz;
    v_world_norm = normalize(mat3(u_model) * a_norm);
    gl_Position = u_proj * u_view * world;
}
"""

_FRAG_SHADER = """#version 330 core
in vec3 v_world_pos;
in vec3 v_world_norm;

uniform vec3 u_cam_pos;
uniform float u_pass_wire;
uniform vec4 u_core_color;
uniform vec4 u_glow_color;
uniform float u_fresnel_power;
uniform float u_glow_boost;

out vec4 fragColor;

void main() {
    if (u_pass_wire < 0.5) {
        fragColor = u_core_color;
        return;
    }
    vec3 N = normalize(v_world_norm);
    vec3 V = normalize(u_cam_pos - v_world_pos);
    float fresnel = pow(1.0 - clamp(abs(dot(N, V)), 0.0, 1.0), u_fresnel_power);
    vec3 hot_white = mix(u_glow_color.rgb, vec3(0.90, 0.98, 1.0), 0.78);
    vec3 wire_col = mix(u_glow_color.rgb, hot_white, fresnel * 0.72);
    float alpha = clamp((0.40 + fresnel * 0.60) * u_glow_color.a, 0.05, 1.0);
    fragColor = vec4(wire_col * (u_glow_boost + fresnel * 1.15), alpha);
}
"""


def _encode_jpeg(frame_bgr: np.ndarray, quality: int = 85) -> bytes:
    if _TURBO_JPEG is not None:
        return _TURBO_JPEG.encode(frame_bgr, quality=quality, pixel_format=TJPF_BGR)
    _, buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes()


def _mat4_perspective(fov_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_deg) * 0.5)
    m = np.zeros((4, 4), dtype=np.float32)
    m[0, 0] = f / max(aspect, 1e-4)
    m[1, 1] = f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = (2.0 * far * near) / (near - far)
    m[3, 2] = -1.0
    return m


def _mat4_translate(x: float, y: float, z: float) -> np.ndarray:
    m = np.eye(4, dtype=np.float32)
    m[0, 3], m[1, 3], m[2, 3] = x, y, z
    return m


def _mat4_rot_y(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([[c, 0, s, 0], [0, 1, 0, 0], [-s, 0, c, 0], [0, 0, 0, 1]], dtype=np.float32)


def _read_glb_accessor(gltf: dict, bin_blob: bytes, acc_idx: int) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    comp_map = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    type_counts = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    dtype = np.dtype(comp_map[acc["componentType"]])
    n_comp = type_counts[acc["type"]]
    count = int(acc["count"])
    offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride = int(bv.get("byteStride", 0))
    elem_bytes = dtype.itemsize * n_comp

    if stride in (0, elem_bytes):
        arr = np.frombuffer(bin_blob, dtype=dtype, count=count * n_comp, offset=offset).copy()
        return arr.reshape((count, n_comp)) if n_comp > 1 else arr

    out = np.empty((count, n_comp), dtype=dtype)
    for i in range(count):
        out[i] = np.frombuffer(bin_blob, dtype=dtype, count=n_comp, offset=offset + i * stride)
    return out if n_comp > 1 else out.reshape(-1)


def load_glb_arkit_asset(glb_path: str, quad_obj_path: str = ""):
    """
    Parses a Blender-exported .glb with ARKit shape keys into normalized [-1, +1] space.
    Maps pure quad boundary edges from quad_obj_path (if provided) so wireframes have zero diagonals.
    """
    with open(glb_path, "rb") as f:
        raw = f.read()
    magic, version, _ = struct.unpack("<4sII", raw[:12])
    if magic != b"glTF" or version != 2:
        raise ValueError(f"Not a valid glTF 2.0 binary (.glb): {glb_path}")

    pos = 12
    gltf_json = None
    bin_blob = b""
    while pos + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack("<I4s", raw[pos : pos + 8])
        chunk_data = raw[pos + 8 : pos + 8 + chunk_len]
        if chunk_type == b"JSON":
            gltf_json = json.loads(chunk_data.decode("utf-8"))
        elif chunk_type == b"BIN\x00":
            bin_blob = chunk_data
        pos += 8 + chunk_len

    mesh = gltf_json["meshes"][0]
    prim = mesh["primitives"][0]
    raw_verts = _read_glb_accessor(gltf_json, bin_blob, prim["attributes"]["POSITION"]).astype(np.float32)
    tris = _read_glb_accessor(gltf_json, bin_blob, prim["indices"]).astype(np.uint32).reshape(-1)

    vmin, vmax = raw_verts.min(axis=0), raw_verts.max(axis=0)
    center = 0.5 * (vmin + vmax)
    span = float(np.max(vmax - vmin)) or 1.0
    scale = 2.0 / span
    base_verts = np.ascontiguousarray((raw_verts - center) * scale, dtype=np.float32)

    # Smooth per-vertex normals for Fresnel rim glow
    t3 = tris.reshape(-1, 3)
    normals = np.zeros_like(base_verts, dtype=np.float32)
    fn = np.cross(base_verts[t3[:, 1]] - base_verts[t3[:, 0]], base_verts[t3[:, 2]] - base_verts[t3[:, 0]])
    np.add.at(normals, t3[:, 0], fn)
    np.add.at(normals, t3[:, 1], fn)
    np.add.at(normals, t3[:, 2], fn)
    normals = np.divide(normals, np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-8)).astype(np.float32)

    # Extract morph targets aligned to ARKIT_52 order
    target_names = mesh.get("extras", {}).get("targetNames", [])
    targets = prim.get("targets", [])
    n_verts = len(base_verts)
    arkit_deltas = np.zeros((len(ARKIT_52), n_verts, 3), dtype=np.float32)
    name_to_idx = {name: i for i, name in enumerate(ARKIT_52)}
    matched = 0
    for t_i, t_dict in enumerate(targets):
        if "POSITION" not in t_dict or t_i >= len(target_names):
            continue
        t_name = target_names[t_i]
        if t_name in name_to_idx:
            delta = _read_glb_accessor(gltf_json, bin_blob, t_dict["POSITION"]).astype(np.float32)
            arkit_deltas[name_to_idx[t_name]] = delta * scale
            matched += 1

    # Extract pure quad boundary edges from paired .obj (via KDTree vertex match)
    edges = None
    if quad_obj_path and os.path.isfile(quad_obj_path):
        obj_v = []
        edge_set = set()
        with open(quad_obj_path, "r", errors="ignore") as f:
            for line in f:
                if line.startswith("v "):
                    p = line.split()
                    if len(p) >= 4:
                        obj_v.append((float(p[1]), float(p[2]), float(p[3])))
                elif line.startswith("f "):
                    toks = line.split()[1:]
                    n = len(toks)
                    if n >= 3:
                        idxs = [int(tk.split("/")[0]) - 1 for tk in toks]
                        for k in range(n):
                            a, b = idxs[k], idxs[(k + 1) % n]
                            edge_set.add((a, b) if a < b else (b, a))
        if obj_v and edge_set:
            ov = np.asarray(obj_v, dtype=np.float32)
            oc = 0.5 * (ov.min(0) + ov.max(0))
            os_ = 2.0 / (float(np.max(ov.max(0) - ov.min(0))) or 1.0)
            ov_norm = (ov - oc) * os_
            tree = cKDTree(base_verts)
            dists, mapped = tree.query(ov_norm, k=1)
            if float(np.median(dists)) < 0.02:
                glb_edges = set()
                for a, b in edge_set:
                    ga, gb = int(mapped[a]), int(mapped[b])
                    if ga != gb:
                        glb_edges.add((ga, gb) if ga < gb else (gb, ga))
                edges = np.asarray(sorted(glb_edges), dtype=np.uint32).reshape(-1)
                print(f"[GLB] Mapped {len(edges)//2:,} pure quad edges from {os.path.basename(quad_obj_path)} (median err={np.median(dists):.5f})")

    if edges is None:
        e_set = set()
        for a, b, c in t3:
            for u, v in ((a, b), (b, c), (c, a)):
                e_set.add((int(u), int(v)) if u < v else (int(v), int(u)))
        edges = np.asarray(sorted(e_set), dtype=np.uint32).reshape(-1)

    print(
        f"[GLB] Loaded {os.path.basename(glb_path)} | Verts={n_verts:,} | "
        f"Tris={len(t3):,} | Edges={len(edges)//2:,} | ARKitKeysMatched={matched}/52"
    )
    return base_verts, normals, tris, edges, arkit_deltas


class ClaireARKitSolver:
    """
    Fast GPU Ridge-regression solver mapping Audio2Face-3D Claire skin deltas (24,002x3)
    to 52 universal ARKit blendshape weights using NVIDIA's bs_skin_Claire.npz frontalMask.
    """

    def __init__(self, model_dir: str, identity_name: str = "Claire", reg: float = 1e-2):
        npz_path = os.path.join(model_dir, f"bs_skin_{identity_name}.npz")
        npz = np.load(npz_path)
        neutral = npz["neutral"].astype(np.float32)
        mask = npz["frontalMask"].astype(np.int64)

        basis = np.zeros((len(mask) * 3, len(ARKIT_52)), dtype=np.float32)
        for i, name in enumerate(ARKIT_52):
            if name not in npz.files:
                continue
            raw_pose = npz[name].astype(np.float32)
            # Auto-detect whether bs_skin stores absolute positions or deltas
            diff = raw_pose - neutral
            delta = diff if np.linalg.norm(diff) < np.linalg.norm(raw_pose) * 0.5 else raw_pose
            basis[:, i] = delta[mask].reshape(-1)

        # Precompute Ridge pseudoinverse P = (B^T B + reg * I)^-1 B^T  -> shape (52, 4262*3)
        btb = basis.T @ basis
        diag_scale = float(np.mean(np.diag(btb))) or 1.0
        gram = btb + (reg * diag_scale) * np.eye(len(ARKIT_52), dtype=np.float32)
        pinv_t = np.linalg.solve(gram, basis.T).T.astype(np.float32)  # (4262*3, 52)

        self.mask = mask
        self._pinv_t_np = pinv_t
        self._use_cuda = torch.cuda.is_available()
        if self._use_cuda:
            dev = torch.device("cuda:0")
            self._mask_t = torch.from_numpy(mask).to(dev)
            self._pinv_t = torch.from_numpy(pinv_t).to(dev)
        print(f"[SOLVER] Loaded {os.path.basename(npz_path)} | frontalMask={len(mask)} verts | GPU={self._use_cuda}")

    def solve_gpu(self, skin_deltas_gpu: torch.Tensor) -> torch.Tensor:
        """skin_deltas_gpu: (T, 24002, 3) raw A2F deltas -> returns (T, 52) weights in [0, 1]."""
        masked = skin_deltas_gpu[:, self._mask_t, :].reshape(skin_deltas_gpu.shape[0], -1)
        weights = masked @ self._pinv_t
        return torch.clamp(weights, 0.0, 1.0)

    def solve_cpu(self, skin_deltas_np: np.ndarray) -> np.ndarray:
        masked = skin_deltas_np[:, self.mask, :].reshape(skin_deltas_np.shape[0], -1)
        return np.clip(masked @ self._pinv_t_np, 0.0, 1.0).astype(np.float32)


def _compile_shader(src: str, shader_type) -> int:
    sh = GL.glCreateShader(shader_type)
    GL.glShaderSource(sh, src)
    GL.glCompileShader(sh)
    if not GL.glGetShaderiv(sh, GL.GL_COMPILE_STATUS):
        raise RuntimeError(GL.glGetShaderInfoLog(sh).decode(errors="ignore"))
    return sh


class HeadlessEGLWireframeRenderer:
    """Thread-affine EGL 1.5 offscreen OpenGL 3.3 Core two-pass Fresnel quad wireframe renderer."""

    def __init__(
        self,
        base_verts: np.ndarray,
        normals: np.ndarray,
        tris: np.ndarray,
        edges: np.ndarray,
        width: int = 720,
        height: int = 720,
        render_cfg: dict | None = None,
    ):
        self.base_verts = np.ascontiguousarray(base_verts, dtype=np.float32)
        self.normals = np.ascontiguousarray(normals, dtype=np.float32)
        self.tris = np.ascontiguousarray(tris, dtype=np.uint32)
        self.edges = np.ascontiguousarray(edges, dtype=np.uint32)
        self.width = int(width)
        self.height = int(height)

        pipe = (render_cfg or {}).get("opengl_pipeline", {})
        p1 = pipe.get("pass_1_core", {})
        p2 = pipe.get("pass_2_wireframe", {})
        self.core_color = [float(x) for x in p1.get("color_output", [0.015, 0.025, 0.055, 1.0])[:4]]
        self.glow_color = [float(x) for x in p2.get("color_output", [0.0, 0.85, 1.0, 1.0])[:4]]
        self.poly_off = [float(x) for x in p1.get("polygon_offset", [1.0, 1.0])[:2]]
        self.glow_boost = 1.0 + float(p2.get("bloom_intensity", 0.35))

        self._req_q: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._init_error = None
        self._thread = threading.Thread(target=self._gl_loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=10.0)
        if self._init_error:
            raise self._init_error

    def _gl_loop(self):
        try:
            dpy = EGL.eglGetDisplay(EGL.EGL_DEFAULT_DISPLAY)
            maj, min_ = EGL.EGLint(), EGL.EGLint()
            if not EGL.eglInitialize(dpy, maj, min_):
                raise RuntimeError("EGL initialization failed")

            cfg_attribs = (EGL.EGLint * 13)(
                EGL.EGL_SURFACE_TYPE, EGL.EGL_PBUFFER_BIT,
                EGL.EGL_BLUE_SIZE, 8,
                EGL.EGL_GREEN_SIZE, 8,
                EGL.EGL_RED_SIZE, 8,
                EGL.EGL_DEPTH_SIZE, 24,
                EGL.EGL_RENDERABLE_TYPE, EGL.EGL_OPENGL_BIT,
                EGL.EGL_NONE,
            )
            num_cfg = EGL.EGLint()
            configs = (EGL.EGLConfig * 1)()
            EGL.eglChooseConfig(dpy, cfg_attribs, configs, 1, ctypes.byref(num_cfg))
            EGL.eglBindAPI(EGL.EGL_OPENGL_API)

            ctx_attribs = (EGL.EGLint * 7)(
                EGL.EGL_CONTEXT_MAJOR_VERSION, 3,
                EGL.EGL_CONTEXT_MINOR_VERSION, 3,
                EGL.EGL_CONTEXT_OPENGL_PROFILE_MASK, EGL.EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT,
                EGL.EGL_NONE,
            )

            if num_cfg.value >= 1:
                cfg = configs[0]
                pb_attribs = (EGL.EGLint * 5)(EGL.EGL_WIDTH, self.width, EGL.EGL_HEIGHT, self.height, EGL.EGL_NONE)
                surf = EGL.eglCreatePbufferSurface(dpy, cfg, pb_attribs)
                ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, ctx_attribs)
                EGL.eglMakeCurrent(dpy, surf, surf, ctx)
            else:
                min_attribs = (EGL.EGLint * 3)(EGL.EGL_RENDERABLE_TYPE, EGL.EGL_OPENGL_BIT, EGL.EGL_NONE)
                EGL.eglChooseConfig(dpy, min_attribs, configs, 1, ctypes.byref(num_cfg))
                cfg = configs[0]
                surf = EGL.EGL_NO_SURFACE
                ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, ctx_attribs)
                EGL.eglMakeCurrent(dpy, surf, surf, ctx)
                fbo = GL.glGenFramebuffers(1)
                GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, fbo)
                rb_col, rb_dep = GL.glGenRenderbuffers(2)
                GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, rb_col)
                GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_RGB8, self.width, self.height)
                GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0, GL.GL_RENDERBUFFER, rb_col)
                GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, rb_dep)
                GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_DEPTH_COMPONENT24, self.width, self.height)
                GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, GL.GL_DEPTH_ATTACHMENT, GL.GL_RENDERBUFFER, rb_dep)

            print(f"[EGL] OpenGL 3.3 Core Wireframe Renderer: {(GL.glGetString(GL.GL_RENDERER) or b'').decode()}")

            vs = _compile_shader(_VERT_SHADER, GL.GL_VERTEX_SHADER)
            fs = _compile_shader(_FRAG_SHADER, GL.GL_FRAGMENT_SHADER)
            self._prog = GL.glCreateProgram()
            GL.glAttachShader(self._prog, vs)
            GL.glAttachShader(self._prog, fs)
            GL.glLinkProgram(self._prog)
            if not GL.glGetProgramiv(self._prog, GL.GL_LINK_STATUS):
                raise RuntimeError(GL.glGetProgramInfoLog(self._prog).decode(errors="ignore"))
            GL.glDeleteShader(vs)
            GL.glDeleteShader(fs)

            self._vao = GL.glGenVertexArrays(1)
            GL.glBindVertexArray(self._vao)

            self._vbo_pos = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._vbo_pos)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, self.base_verts.nbytes, self.base_verts, GL.GL_STREAM_DRAW)
            GL.glEnableVertexAttribArray(0)
            GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, ctypes.c_void_p(0))

            self._vbo_norm = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._vbo_norm)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, self.normals.nbytes, self.normals, GL.GL_STATIC_DRAW)
            GL.glEnableVertexAttribArray(1)
            GL.glVertexAttribPointer(1, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, ctypes.c_void_p(0))

            self._ebo_tris = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self._ebo_tris)
            GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, self.tris.nbytes, self.tris, GL.GL_STATIC_DRAW)

            self._ebo_edges = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self._ebo_edges)
            GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, self.edges.nbytes, self.edges, GL.GL_STATIC_DRAW)

            GL.glBindVertexArray(0)
            GL.glViewport(0, 0, self.width, self.height)
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glClearColor(0.010, 0.015, 0.032, 1.0)
            GL.glPixelStorei(GL.GL_PACK_ALIGNMENT, 1)

            self._ready.set()
            while True:
                item = self._req_q.get()
                if item is None:
                    break
                verts, yaw_deg, resp_q = item
                resp_q.put(self._draw_frame(verts, yaw_deg))

            EGL.eglDestroyContext(dpy, ctx)
            if surf != EGL.EGL_NO_SURFACE:
                EGL.eglDestroySurface(dpy, surf)
            EGL.eglTerminate(dpy)
        except Exception as exc:
            self._init_error = exc
            self._ready.set()

    def _draw_frame(self, verts: np.ndarray, yaw_deg: float) -> np.ndarray:
        GL.glDepthMask(GL.GL_TRUE)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glUseProgram(self._prog)

        zoom = 2.90
        model = np.ascontiguousarray(_mat4_rot_y(yaw_deg), dtype=np.float32)
        view = np.ascontiguousarray(_mat4_translate(0.0, 0.0, -zoom), dtype=np.float32)
        proj = np.ascontiguousarray(_mat4_perspective(38.0, float(self.width) / float(self.height), 0.1, 50.0), dtype=np.float32)

        GL.glUniformMatrix4fv(GL.glGetUniformLocation(self._prog, "u_model"), 1, GL.GL_TRUE, model)
        GL.glUniformMatrix4fv(GL.glGetUniformLocation(self._prog, "u_view"), 1, GL.GL_TRUE, view)
        GL.glUniformMatrix4fv(GL.glGetUniformLocation(self._prog, "u_proj"), 1, GL.GL_TRUE, proj)
        GL.glUniform3f(GL.glGetUniformLocation(self._prog, "u_cam_pos"), 0.0, 0.0, zoom)
        GL.glUniform4f(GL.glGetUniformLocation(self._prog, "u_core_color"), *self.core_color)
        GL.glUniform4f(GL.glGetUniformLocation(self._prog, "u_glow_color"), *self.glow_color)
        GL.glUniform1f(GL.glGetUniformLocation(self._prog, "u_fresnel_power"), 2.4)
        GL.glUniform1f(GL.glGetUniformLocation(self._prog, "u_glow_boost"), self.glow_boost)

        v_contig = np.ascontiguousarray(verts, dtype=np.float32)
        GL.glBindVertexArray(self._vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._vbo_pos)
        GL.glBufferSubData(GL.GL_ARRAY_BUFFER, 0, v_contig.nbytes, v_contig)

        # PASS 1: Solid dark occlusion core
        GL.glUniform1f(GL.glGetUniformLocation(self._prog, "u_pass_wire"), 0.0)
        GL.glDisable(GL.GL_BLEND)
        GL.glDepthFunc(GL.GL_LESS)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glPolygonOffset(self.poly_off[0], self.poly_off[1])
        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self._ebo_tris)
        GL.glDrawElements(GL.GL_TRIANGLES, len(self.tris), GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))

        # PASS 2: Pure quad-boundary glowing cyan wireframe
        GL.glUniform1f(GL.glGetUniformLocation(self._prog, "u_pass_wire"), 1.0)
        GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glLineWidth(1.0)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE)
        GL.glDepthMask(GL.GL_FALSE)
        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self._ebo_edges)
        GL.glDrawElements(GL.GL_LINES, len(self.edges), GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))

        GL.glDepthMask(GL.GL_TRUE)
        GL.glDepthFunc(GL.GL_LESS)
        GL.glDisable(GL.GL_BLEND)
        GL.glBindVertexArray(0)

        raw = GL.glReadPixels(0, 0, self.width, self.height, GL.GL_BGR, GL.GL_UNSIGNED_BYTE)
        img = np.frombuffer(raw, dtype=np.uint8).reshape(self.height, self.width, 3)
        return np.ascontiguousarray(img[::-1])

    def render(self, verts: np.ndarray, yaw_deg: float = 0.0) -> np.ndarray:
        resp_q: queue.Queue = queue.Queue(maxsize=1)
        self._req_q.put((verts, yaw_deg, resp_q))
        return resp_q.get()


@Pyro5.api.expose
@Pyro5.api.behavior(instance_mode="single")
class TalkingHeadService:
    def __init__(
        self,
        source_image_path: str = "",
        steps_override: int = None,
        default_emotion: str = "auto",
        default_intensity: float = 0.85,
    ):
        self.source_image = os.path.abspath(source_image_path) if source_image_path else ""
        self.model_dir = os.environ.get("A2F_MODEL_DIR", "/python/core_models/a2f_v3")
        self.trt_cache_dir = os.environ.get("A2F_TRT_CACHE", "/python/trt_cache")
        os.makedirs(self.trt_cache_dir, exist_ok=True)

        self.avatar_glb = os.environ.get(
            "A2F_AVATAR_GLB",
            "/python/blender/eve/Female_Head_OpenEyes_Quad18k/eve_arkit.glb",
        )
        self.avatar_obj = os.environ.get(
            "A2F_AVATAR_OBJ",
            "/python/blender/eve/Female_Head_OpenEyes_Quad18k/eve.obj",
        )
        self.avatar_json = os.environ.get(
            "A2F_AVATAR_JSON",
            "/python/blender/eve/Female_Head_OpenEyes_Quad18k/eve.json",
        )

        self.target_fps = float(os.environ.get("A2F_TARGET_FPS", "60"))
        self.render_res = int(os.environ.get("A2F_RENDER_RES", "720"))
        self.identity_idx = int(os.environ.get("A2F_IDENTITY_IDX", "0")) % len(IDENTITIES)
        self.identity_name = IDENTITIES[self.identity_idx]
        self.jpeg_quality = int(os.environ.get("DITTO_JPEG_QUALITY", "85"))
        self.default_emotion = default_emotion.lower().strip()
        self.default_intensity = float(np.clip(default_intensity, 0.0, 1.0))

        onnx_path = os.path.join(self.model_dir, "network.onnx")
        providers = [
            (
                "TensorrtExecutionProvider",
                {
                    "device_id": 0,
                    "trt_fp16_enable": True,
                    "trt_engine_cache_enable": True,
                    "trt_engine_cache_path": self.trt_cache_dir,
                },
            ),
            ("CUDAExecutionProvider", {"device_id": 0}),
            "CPUExecutionProvider",
        ]
        print(f"[A2F-3D] Loading {onnx_path} (identity={self.identity_name}, fps={self.target_fps})...")
        self.ort_sess = ort.InferenceSession(onnx_path, providers=providers)
        print(f"[A2F-3D] Active providers: {self.ort_sess.get_providers()}")

        # Load A2F Claire blendshape solver + Eve ARKit GLB morph asset
        self.solver = ClaireARKitSolver(self.model_dir, identity_name=self.identity_name)
        render_cfg = {}
        if os.path.isfile(self.avatar_json):
            with open(self.avatar_json, "r", encoding="utf-8") as f:
                render_cfg = json.load(f)

        self.eve_base, self.eve_norms, self.eve_tris, self.eve_edges, self.eve_deltas = load_glb_arkit_asset(
            self.avatar_glb, quad_obj_path=self.avatar_obj
        )

        self._init_gpu_buffers()
        self.renderer = HeadlessEGLWireframeRenderer(
            self.eve_base, self.eve_norms, self.eve_tris, self.eve_edges,
            width=self.render_res, height=self.render_res, render_cfg=render_cfg,
        )
        self.lock = threading.Lock()
        self._active_session = None

        print("[A2F-3D] Warming up TensorRT + ARKit Solver + Eve Wireframe EGL pipeline...")
        w_verts, _, _ = self._run_a2f_window(
            np.zeros(16000, dtype=np.float32),
            self._build_emotion_vector("neutral", 0.0, n_frames=30),
            np.zeros((2, 2, 1, 256), dtype=np.float32),
        )
        _ = self.renderer.render(w_verts[0], 0.0)
        print(
            f"[A2F-3D] Engine Ready | Asset={os.path.basename(self.avatar_glb)} | "
            f"FPS={self.target_fps} | Res={self.render_res}px | JPEG={'TurboJPEG' if _TURBO_JPEG else 'OpenCV'}"
        )

    def _init_gpu_buffers(self) -> None:
        self._use_cuda_io = torch.cuda.is_available()
        if not self._use_cuda_io:
            self._rng = np.random.default_rng()
            return
        dev = torch.device("cuda:0")
        self._gpu_window = torch.empty((1, 16000), device=dev, dtype=torch.float32)
        self._gpu_identity = torch.zeros((1, len(IDENTITIES)), device=dev, dtype=torch.float32)
        self._gpu_identity[0, self.identity_idx] = 1.0
        self._gpu_emotion = torch.empty((1, 30, len(A2F_EMOTIONS)), device=dev, dtype=torch.float32)
        self._gpu_in_lat = torch.empty((2, 2, 1, 256), device=dev, dtype=torch.float32)
        self._gpu_noise = torch.empty((1, 3, 60, 88831), device=dev, dtype=torch.float32)
        self._gpu_pred = torch.empty((1, 60, 88831), device=dev, dtype=torch.float32)
        self._gpu_out_lat = torch.empty((2, 2, 1, 256), device=dev, dtype=torch.float32)

        # Eve ARKit base + 52 morph target delta matrix resident in VRAM (~10 MB)
        self._gpu_eve_base = torch.from_numpy(self.eve_base).to(dev)
        self._gpu_eve_deltas_flat = torch.from_numpy(
            self.eve_deltas.reshape(len(ARKIT_52), -1)
        ).to(dev)

    def _normalize_audio_input(self, audio_input, default_sr: int = 24000) -> tuple[np.ndarray, int]:
        if isinstance(audio_input, (list, tuple)):
            segs = [self._normalize_audio_input(x, default_sr)[0] for x in audio_input if x is not None and len(x) > 0]
            return np.ascontiguousarray(np.concatenate(segs) if segs else np.zeros(640, dtype=np.float32)), 16000
        if isinstance(audio_input, np.ndarray):
            speech, sr = audio_input.astype(np.float32), default_sr
        elif isinstance(audio_input, (bytes, bytearray, memoryview)):
            raw_bytes = bytes(audio_input)
            try:
                speech, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32")
            except Exception:
                speech, sr = np.frombuffer(raw_bytes, dtype=np.float32).copy(), default_sr
        else:
            raise TypeError(f"Unsupported audio_data type: {type(audio_input)}")
        return self._resample_to_16k(speech, sr), 16000

    def _resample_to_16k(self, speech: np.ndarray, sr: int) -> np.ndarray:
        if speech.ndim > 1:
            speech = speech.mean(axis=1)
        speech = np.ascontiguousarray(speech, dtype=np.float32)
        if sr == 16000 or speech.size == 0:
            return speech
        if sr == 24000:
            return np.ascontiguousarray(resample_poly(speech, 2, 3), dtype=np.float32)
        return np.ascontiguousarray(librosa.resample(speech, orig_sr=sr, target_sr=16000), dtype=np.float32)

    def _infer_prosody_emotion(self, speech_16k: np.ndarray) -> str:
        if len(speech_16k) < 640:
            return "neutral"
        rms = librosa.feature.rms(y=speech_16k, frame_length=512, hop_length=160)[0]
        mean_rms = float(np.mean(rms))
        crest = float(np.percentile(rms, 95) / (mean_rms + 1e-6))
        centroid = float(np.mean(librosa.feature.spectral_centroid(y=speech_16k, sr=16000, n_fft=512, hop_length=160)[0]))
        arousal = float(np.clip((mean_rms - 0.04) / 0.14, 0.0, 1.0))
        brightness = float(np.clip((centroid - 1300.0) / 1400.0, 0.0, 1.0))
        scores = {
            "joy": arousal * brightness * 0.85,
            "amazement": max(0.0, (crest - 1.8) * 0.45) * brightness,
            "sadness": (1.0 - arousal) * (1.0 - brightness) * 0.65,
            "neutral": 0.35,
        }
        return max(scores, key=scores.get)

    def _build_emotion_vector(self, emotion: str, intensity: float, n_frames: int = 30) -> np.ndarray:
        vec = np.zeros((1, n_frames, len(A2F_EMOTIONS)), dtype=np.float32)
        idx = EMOTION_ALIASES.get(emotion.lower().strip(), -1)
        if idx >= 0:
            vec[:, :, idx] = float(np.clip(intensity, 0.0, 1.0))
        return vec

    def _slice_audio_for_frame(self, pcm_16k: np.ndarray, frame_idx: int) -> bytes:
        start = int(round(frame_idx * 16000.0 / self.target_fps))
        end = int(round((frame_idx + 1) * 16000.0 / self.target_fps))
        expected = end - start
        sl = pcm_16k[start:end]
        if sl.size < expected:
            sl = np.pad(sl, (0, expected - sl.size))
        return np.ascontiguousarray(sl, dtype=np.float32).tobytes()

    def _run_a2f_window(
        self,
        window_16k: np.ndarray,
        emo_vec: np.ndarray,
        latents: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Returns (eve_morphed_verts_30xNx3, arkit_weights_30x52, next_latents)."""
        if self._use_cuda_io:
            self._gpu_window.copy_(torch.from_numpy(window_16k.reshape(1, 16000)))
            self._gpu_emotion.copy_(torch.from_numpy(emo_vec))
            self._gpu_in_lat.copy_(torch.from_numpy(latents))
            self._gpu_noise.normal_()
            torch.cuda.synchronize()

            iob = self.ort_sess.io_binding()
            iob.bind_input("window", "cuda", 0, np.float32, (1, 16000), self._gpu_window.data_ptr())
            iob.bind_input("identity", "cuda", 0, np.float32, (1, len(IDENTITIES)), self._gpu_identity.data_ptr())
            iob.bind_input("emotion", "cuda", 0, np.float32, (1, 30, len(A2F_EMOTIONS)), self._gpu_emotion.data_ptr())
            iob.bind_input("input_latents", "cuda", 0, np.float32, (2, 2, 1, 256), self._gpu_in_lat.data_ptr())
            iob.bind_input("noise", "cuda", 0, np.float32, (1, 3, 60, 88831), self._gpu_noise.data_ptr())
            iob.bind_output("prediction", "cuda", 0, np.float32, (1, 60, 88831), self._gpu_pred.data_ptr())
            iob.bind_output("output_latents", "cuda", 0, np.float32, (2, 2, 1, 256), self._gpu_out_lat.data_ptr())

            self.ort_sess.run_with_iobinding(iob)
            iob.synchronize_outputs()

            skin_deltas = self._gpu_pred[0, 15:45, :SKIN_FLOATS].view(30, SKIN_VERTS, 3)
            weights_gpu = self.solver.solve_gpu(skin_deltas)  # (30, 52)
            eve_disp = (weights_gpu @ self._gpu_eve_deltas_flat).view(30, len(self.eve_base), 3)
            eve_verts = self._gpu_eve_base.unsqueeze(0) + eve_disp

            return (
                eve_verts.cpu().numpy(),
                weights_gpu.cpu().numpy(),
                self._gpu_out_lat.cpu().numpy(),
            )

        ident = np.zeros((1, len(IDENTITIES)), dtype=np.float32)
        ident[0, self.identity_idx] = 1.0
        noise = self._rng.standard_normal((1, 3, 60, 88831), dtype=np.float32)
        prediction, output_latents = self.ort_sess.run(
            None,
            {
                "window": window_16k.reshape(1, 16000).astype(np.float32),
                "identity": ident,
                "emotion": emo_vec.astype(np.float32),
                "input_latents": latents.astype(np.float32),
                "noise": noise,
            },
        )
        skin_deltas = prediction[0, 15:45, :SKIN_FLOATS].reshape(30, SKIN_VERTS, 3)
        weights = self.solver.solve_cpu(skin_deltas)
        eve_disp = (weights @ self.eve_deltas.reshape(len(ARKIT_52), -1)).reshape(30, len(self.eve_base), 3)
        return self.eve_base[None] + eve_disp, weights, output_latents

    @Pyro5.api.expose
    def solve_arkit_weights(
        self, audio_data, sample_rate: int = 16000, emotion: str = "auto", intensity: float = None
    ) -> dict:
        """Lightweight RPC: returns raw 60 FPS (T, 52) ARKit float32 bytes (~12 KB/s) for local GPU rendering."""
        speech_16k, _ = self._normalize_audio_input(audio_data, default_sr=sample_rate)
        emo = emotion.lower().strip()
        if emo == "auto":
            emo = self._infer_prosody_emotion(speech_16k)
        inten = self.default_intensity if intensity is None else float(np.clip(intensity, 0.0, 1.0))
        emo_vec = self._build_emotion_vector(emo, inten, n_frames=30)

        wbuf = np.concatenate([np.zeros(4000, dtype=np.float32), speech_16k])
        latents = np.zeros((2, 2, 1, 256), dtype=np.float32)
        all_w = []
        total_expected = int(np.ceil(speech_16k.size * 60.0 / 16000.0))

        with self.lock:
            while sum(len(x) for x in all_w) < total_expected:
                if wbuf.size < 16000:
                    win = np.pad(wbuf, (0, 16000 - wbuf.size))
                    wbuf = np.zeros(0, dtype=np.float32)
                else:
                    win = wbuf[:16000]
                    wbuf = wbuf[8000:]
                _, w30, latents = self._run_a2f_window(win, emo_vec, latents)
                all_w.append(w30)

        weights = np.concatenate(all_w, axis=0)[:total_expected].astype(np.float32)
        return {
            "weights_bytes": weights.tobytes(),
            "num_frames": int(weights.shape[0]),
            "fps": 60.0,
            "names": ARKIT_52,
            "emotion": emo,
        }

    @Pyro5.api.expose
    def set_emotion(self, emotion: str = "auto", intensity: float = 0.85) -> dict:
        self.default_emotion = str(emotion).lower().strip()
        self.default_intensity = float(np.clip(intensity, 0.0, 1.0))
        return {"emotion": self.default_emotion, "intensity": self.default_intensity}

    @Pyro5.api.expose
    def convert2face(
        self, audio_data, emotion: str = None, intensity: float = None,
        crop_scale: float = 2.3, overlap_v2: int = 10, prebuffer_frames: int = 15,
    ):
        speech_16k, _ = self._normalize_audio_input(audio_data, default_sr=24000)
        target_emo = (emotion if emotion is not None else self.default_emotion).lower().strip()
        if target_emo == "auto":
            target_emo = self._infer_prosody_emotion(speech_16k)
        sid = self.start_session(
            emotion=target_emo, crop_scale=crop_scale,
            prebuffer_seconds=float(prebuffer_frames) / max(1.0, self.target_fps),
        )
        try:
            self.push_audio_chunk(sid, speech_16k.tobytes(), sample_rate=16000, is_last=True)
            yield from self.stream_session_frames(sid, preroll_timeout=15.0, batch_size=1)
        finally:
            self.abort_session(sid)

    @Pyro5.api.expose
    def start_session(self, emotion: str = "neutral", crop_scale: float = 2.3, prebuffer_seconds: float = 0.6) -> str:
        prebuffer_frames = max(1, int(round(float(np.clip(prebuffer_seconds, 0.0, 4.0)) * self.target_fps)))
        prev = self._active_session
        if prev is not None and not prev["closed"].is_set():
            self.abort_session(prev["id"])

        session_id = uuid.uuid4().hex
        self.lock.acquire()
        lock_state = {"released": False}
        lock_guard = threading.Lock()

        def _release_lock():
            with lock_guard:
                if not lock_state["released"]:
                    lock_state["released"] = True
                    try:
                        self.lock.release()
                    except RuntimeError:
                        pass

        self._active_session = {
            "id": session_id,
            "emotion": str(emotion).lower().strip(),
            "intensity": self.default_intensity,
            "prebuffer_frames": prebuffer_frames,
            "encoded_queue": queue.Queue(),
            "prebuffer_ready": threading.Event(),
            "closed": threading.Event(),
            "run_lock": threading.Lock(),
            "release_lock": _release_lock,
            "pcm_all": np.zeros(0, dtype=np.float32),
            "window_buf": np.zeros(4000, dtype=np.float32),
            "latents": np.zeros((2, 2, 1, 256), dtype=np.float32),
            "frame_idx": 0,
            "worker_error": [],
        }
        return session_id

    @Pyro5.api.expose
    def push_audio_chunk(
        self, session_id: str, audio_chunk_bytes: bytes, sample_rate: int = 24000, is_last: bool = False
    ) -> bool:
        sess = self._active_session
        if not sess or sess["id"] != session_id or sess["closed"].is_set():
            return False

        try:
            with sess["run_lock"]:
                if audio_chunk_bytes:
                    raw_np = np.frombuffer(bytes(audio_chunk_bytes), dtype=np.float32).copy()
                    speech_16k = self._resample_to_16k(raw_np, int(sample_rate))
                    if speech_16k.size > 0:
                        sess["pcm_all"] = np.concatenate([sess["pcm_all"], speech_16k])
                        sess["window_buf"] = np.concatenate([sess["window_buf"], speech_16k])

                emo_name = sess["emotion"]
                if emo_name == "auto" and sess["pcm_all"].size >= 640:
                    emo_name = self._infer_prosody_emotion(sess["pcm_all"][-16000:])
                emo_vec = self._build_emotion_vector(emo_name, sess["intensity"], n_frames=30)

                while sess["window_buf"].size >= 16000:
                    win = np.ascontiguousarray(sess["window_buf"][:16000], dtype=np.float32)
                    sess["window_buf"] = sess["window_buf"][8000:]
                    eve_v, _, sess["latents"] = self._run_a2f_window(win, emo_vec, sess["latents"])
                    self._render_and_enqueue(sess, eve_v)

                if is_last:
                    total_expected = int(np.ceil(sess["pcm_all"].size * self.target_fps / 16000.0))
                    while sess["frame_idx"] < total_expected:
                        if sess["window_buf"].size < 16000:
                            pad = np.zeros(16000 - sess["window_buf"].size, dtype=np.float32)
                            win = np.ascontiguousarray(np.concatenate([sess["window_buf"], pad]), dtype=np.float32)
                            sess["window_buf"] = np.zeros(0, dtype=np.float32)
                        else:
                            win = np.ascontiguousarray(sess["window_buf"][:16000], dtype=np.float32)
                            sess["window_buf"] = sess["window_buf"][8000:]
                        eve_v, _, sess["latents"] = self._run_a2f_window(win, emo_vec, sess["latents"])
                        self._render_and_enqueue(sess, eve_v, max_frame_idx=total_expected)

                    sess["encoded_queue"].put(None)
                    sess["prebuffer_ready"].set()
            return True
        except Exception as exc:
            sess["worker_error"].append(exc)
            self.abort_session(session_id)
            raise RuntimeError(f"push_audio_chunk failed ({type(exc).__name__}): {exc}") from None

    def _render_and_enqueue(self, sess: dict, eve_verts_seq: np.ndarray, max_frame_idx: int = None):
        native_frames = eve_verts_seq.shape[0]
        step = 60.0 / self.target_fps
        cursor = 0.0
        while int(round(cursor)) < native_frames:
            if max_frame_idx is not None and sess["frame_idx"] >= max_frame_idx:
                break
            src_idx = int(round(cursor))
            # Subtle alive head sway (±3 deg)
            yaw = 2.8 * math.sin(sess["frame_idx"] / max(1.0, self.target_fps) * 0.65)
            frame_bgr = self.renderer.render(eve_verts_seq[src_idx], yaw_deg=yaw)
            jpeg_bytes = _encode_jpeg(frame_bgr, self.jpeg_quality)
            pcm_bytes = self._slice_audio_for_frame(sess["pcm_all"], sess["frame_idx"])

            sess["encoded_queue"].put((jpeg_bytes, pcm_bytes, sess["frame_idx"]))
            sess["frame_idx"] += 1
            if sess["frame_idx"] >= sess["prebuffer_frames"]:
                sess["prebuffer_ready"].set()
            cursor += step

    @Pyro5.api.expose
    def stream_session_frames(self, session_id: str, preroll_timeout: float = 15.0, batch_size: int = 1):
        sess = self._active_session
        if not sess or sess["id"] != session_id:
            return
        batch_n = max(1, int(batch_size))
        try:
            sess["prebuffer_ready"].wait(timeout=preroll_timeout)
            if batch_n == 1:
                while True:
                    packet = sess["encoded_queue"].get()
                    if packet is None:
                        break
                    yield packet
            else:
                eos = False
                while not eos:
                    first = sess["encoded_queue"].get()
                    if first is None:
                        break
                    batch = [first]
                    while len(batch) < batch_n:
                        try:
                            nxt = sess["encoded_queue"].get(timeout=0.12)
                        except queue.Empty:
                            break
                        if nxt is None:
                            eos = True
                            break
                        batch.append(nxt)
                    yield batch
            if sess["worker_error"]:
                raise sess["worker_error"][0]
        finally:
            if not sess["closed"].is_set():
                self.abort_session(session_id)

    @Pyro5.api.expose
    def abort_session(self, session_id: str) -> None:
        sess = self._active_session
        if not sess or sess["id"] != session_id:
            return
        sess["closed"].set()
        sess["encoded_queue"].put(None)
        sess["prebuffer_ready"].set()
        sess["release_lock"]()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DeloresOS Audio2Face-3D + Eve ARKit Wireframe Server")
    parser.add_argument("--image", default="")
    parser.add_argument("--host", default=os.environ.get("PYRO_HOST", "172.31.2.221"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("A2F_PYRO_PORT", "9110")))
    parser.add_argument("--ns-host", default=os.environ.get("PYRO_NS_HOST", "172.31.2.221"))
    parser.add_argument("--ns-port", type=int, default=int(os.environ.get("PYRO_NS_PORT", "9090")))
    parser.add_argument("--name", default=os.environ.get("A2F_PYRO_NAME", "delores.talking_head"))
    parser.add_argument("--test", action="store_true", help="Render a demo MP4 + sample JPGs and exit")
    parser.add_argument("--wav", default="", help="Optional WAV file for --test demo")
    parser.add_argument("--out-mp4", default="/tmp/eve_a2f_demo.mp4", help="Output MP4 path for --test")
    args = parser.parse_args()

    service = TalkingHeadService(source_image_path=args.image)
    if args.test:
        if args.wav and os.path.isfile(args.wav):
            wav_bytes = open(args.wav, "rb").read()
            pcm_16k, _ = service._normalize_audio_input(wav_bytes, default_sr=24000)
        else:
            t = np.arange(48000, dtype=np.float32) / 16000.0
            pcm_16k = (0.22 * np.sin(2 * np.pi * 190 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 3.5 * t))).astype(np.float32)

        t0 = time.perf_counter()
        sid = service.start_session(emotion="joy", prebuffer_seconds=0.15)
        service.push_audio_chunk(sid, pcm_16k.tobytes(), sample_rate=16000, is_last=True)
        frames = list(service.stream_session_frames(sid))
        dt = time.perf_counter() - t0
        print(f"[DEMO] Rendered {len(frames)} frames in {dt:.3f}s ({len(frames)/max(dt, 1e-6):.1f} FPS)")

        if frames:
            open("/tmp/eve_a2f_frame0.jpg", "wb").write(frames[0][0])
            open("/tmp/eve_a2f_mid.jpg", "wb").write(frames[len(frames)//2][0])
            sf.write("/tmp/eve_a2f_audio.wav", pcm_16k, 16000)
            ff = subprocess.Popen(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-f", "image2pipe", "-vcodec", "mjpeg", "-framerate", str(int(service.target_fps)), "-i", "-",
                    "-i", "/tmp/eve_a2f_audio.wav",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
                    "-c:a", "aac", "-shortest", args.out_mp4,
                ],
                stdin=subprocess.PIPE,
            )
            for jpg, _, _ in frames:
                ff.stdin.write(jpg)
            ff.stdin.close()
            ff.wait()
            print(f"[DEMO] Saved {args.out_mp4} + /tmp/eve_a2f_frame0.jpg + /tmp/eve_a2f_mid.jpg")
        sys.exit(0)

    daemon = Pyro5.server.Daemon(host=args.host, port=args.port)
    uri = daemon.register(service, objectId="face")
    ns = Pyro5.core.locate_ns(host=args.ns_host, port=args.ns_port)
    ns.register(args.name, uri)
    print(f"[A2F-3D] Registered '{args.name}' -> {uri}")
    daemon.requestLoop()
