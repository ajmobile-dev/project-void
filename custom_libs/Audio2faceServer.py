#!/python/.venv/bin/python
"""
Drop-in Audio2Face-3D Pyro5 Server (Audio2faceServer.py)
100% API, Pyro5 marshal/thread, and (jpeg_bytes, pcm_bytes, frame_idx)
wire parity with LP_voice2face.py — accelerated on void-media via
ONNX Runtime TensorRT IOBinding + Headless EGL 1.5 GLSL 3.30 + TurboJPEG.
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
import queue
import threading
import uuid
import cv2
import numpy as np
import soundfile as sf
import librosa
import torch
import onnxruntime as ort
from scipy.signal import resample_poly
from OpenGL import EGL, GL
import Pyro5.api
import Pyro5

cv2.setNumThreads(int(os.environ.get("LP_CV2_THREADS", "4")))

try:
    from turbojpeg import TurboJPEG, TJPF_BGR
    _TURBO_JPEG = TurboJPEG()
except Exception:
    _TURBO_JPEG = None

# Exact Pyro5 config parity with LP_voice2face.py
Pyro5.config.SERIALIZER = "marshal"
Pyro5.config.SERVERTYPE = "thread"
Pyro5.config.DETAILED_TRACEBACK = True

A2F_EMOTIONS = [
    "amazement",
    "anger",
    "cheekiness",
    "disgust",
    "fear",
    "grief",
    "joy",
    "outofbreath",
    "pain",
    "sadness",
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

IDENTITIES = ["Claire", "James", "Mark"]
SKIN_VERTS = 24002
SKIN_FLOATS = SKIN_VERTS * 3
TONGUE_VERTS = 5602
TONGUE_FLOATS = TONGUE_VERTS * 3

_VERT_SHADER = """#version 330 core
layout(location = 0) in vec3 in_pos;
uniform float u_point_size;
uniform float u_fov_scale;
uniform float u_aspect;
uniform float u_cam_z;
out float v_depth;
void main() {
    vec3 cam = vec3(in_pos.x, in_pos.y, in_pos.z - u_cam_z);
    float near_p = 0.1;
    float far_p = 10.0;
    float z_ndc = (-(far_p + near_p) * cam.z - 2.0 * far_p * near_p) / (far_p - near_p);
    gl_Position = vec4(cam.x * u_fov_scale / u_aspect, cam.y * u_fov_scale, z_ndc, -cam.z);
    v_depth = in_pos.z;
    gl_PointSize = max(1.5, u_point_size * (2.2 / max(0.5, -cam.z)));
}
"""

_FRAG_SHADER = """#version 330 core
in float v_depth;
uniform vec3 u_base_color;
out vec4 out_color;
void main() {
    vec2 c = gl_PointCoord - vec2(0.5);
    float r2 = dot(c, c);
    if (r2 > 0.25) discard;
    float shade = clamp((v_depth + 0.55) / 1.05, 0.18, 1.0);
    float core = 1.0 - smoothstep(0.08, 0.25, r2) * 0.35;
    vec3 col = u_base_color * shade * core;
    out_color = vec4(col, 1.0);
}
"""


def _encode_jpeg(frame_bgr: np.ndarray, quality: int = 85) -> bytes:
    if _TURBO_JPEG is not None:
        return _TURBO_JPEG.encode(frame_bgr, quality=quality, pixel_format=TJPF_BGR)
    _, buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes()


def _compile_shader(src: str, shader_type) -> int:
    sh = GL.glCreateShader(shader_type)
    GL.glShaderSource(sh, src)
    GL.glCompileShader(sh)
    if not GL.glGetShaderiv(sh, GL.GL_COMPILE_STATUS):
        log = GL.glGetShaderInfoLog(sh).decode(errors="ignore")
        raise RuntimeError(f"GLSL compile failed: {log}")
    return sh


class HeadlessEGLPointCloudRenderer:
    """
    Thread-affine EGL 1.5 offscreen OpenGL 3.30 renderer.
    Uses VAO/VBOs + perspective depth-lit circular point sprites.
    """

    def __init__(self, width: int = 720, height: int = 720, point_size: float = 3.2):
        self.width = int(width)
        self.height = int(height)
        self.point_size = float(point_size)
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

            if num_cfg.value >= 1:
                cfg = configs[0]
                pb_attribs = (EGL.EGLint * 5)(
                    EGL.EGL_WIDTH, self.width,
                    EGL.EGL_HEIGHT, self.height,
                    EGL.EGL_NONE,
                )
                surf = EGL.eglCreatePbufferSurface(dpy, cfg, pb_attribs)
                ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, None)
                EGL.eglMakeCurrent(dpy, surf, surf, ctx)
            else:
                min_attribs = (EGL.EGLint * 3)(
                    EGL.EGL_RENDERABLE_TYPE, EGL.EGL_OPENGL_BIT,
                    EGL.EGL_NONE,
                )
                EGL.eglChooseConfig(dpy, min_attribs, configs, 1, ctypes.byref(num_cfg))
                if num_cfg.value < 1:
                    raise RuntimeError("No valid EGL OpenGL config found")
                cfg = configs[0]
                surf = EGL.EGL_NO_SURFACE
                ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, None)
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

            renderer_str = (GL.glGetString(GL.GL_RENDERER) or b"unknown").decode(errors="ignore")
            print(f"[A2F-3D] EGL OpenGL Renderer: {renderer_str}")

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

            self._u_point_size = GL.glGetUniformLocation(self._prog, "u_point_size")
            self._u_fov_scale = GL.glGetUniformLocation(self._prog, "u_fov_scale")
            self._u_aspect = GL.glGetUniformLocation(self._prog, "u_aspect")
            self._u_cam_z = GL.glGetUniformLocation(self._prog, "u_cam_z")
            self._u_base_color = GL.glGetUniformLocation(self._prog, "u_base_color")

            self._vao = GL.glGenVertexArrays(1)
            self._vbo = GL.glGenBuffers(1)
            GL.glBindVertexArray(self._vao)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._vbo)
            GL.glBufferData(
                GL.GL_ARRAY_BUFFER,
                (SKIN_VERTS + TONGUE_VERTS) * 12,
                None,
                GL.GL_STREAM_DRAW,
            )
            GL.glEnableVertexAttribArray(0)
            GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)

            GL.glViewport(0, 0, self.width, self.height)
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
            GL.glClearColor(0.02, 0.03, 0.05, 1.0)
            GL.glPixelStorei(GL.GL_PACK_ALIGNMENT, 1)

            self._ready.set()

            while True:
                item = self._req_q.get()
                if item is None:
                    break
                skin_v, tongue_v, resp_q = item
                resp_q.put(self._draw_frame(skin_v, tongue_v))

            EGL.eglDestroyContext(dpy, ctx)
            if surf != EGL.EGL_NO_SURFACE:
                EGL.eglDestroySurface(dpy, surf)
            EGL.eglTerminate(dpy)
        except Exception as exc:
            self._init_error = exc
            self._ready.set()

    def _draw_frame(self, skin_v: np.ndarray, tongue_v: np.ndarray) -> np.ndarray:
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glUseProgram(self._prog)
        GL.glUniform1f(self._u_point_size, self.point_size)
        GL.glUniform1f(self._u_fov_scale, 2.75)  # ~40 deg vertical FOV
        GL.glUniform1f(self._u_aspect, float(self.width) / float(self.height))
        GL.glUniform1f(self._u_cam_z, 2.25)

        GL.glBindVertexArray(self._vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._vbo)

        if skin_v is not None and skin_v.size > 0:
            s_contig = np.ascontiguousarray(skin_v, dtype=np.float32)
            GL.glBufferSubData(GL.GL_ARRAY_BUFFER, 0, s_contig.nbytes, s_contig)
            GL.glUniform3f(self._u_base_color, 0.28, 0.85, 1.0)
            GL.glDrawArrays(GL.GL_POINTS, 0, len(s_contig))

        if tongue_v is not None and tongue_v.size > 0:
            t_contig = np.ascontiguousarray(tongue_v, dtype=np.float32)
            GL.glBufferSubData(GL.GL_ARRAY_BUFFER, 0, t_contig.nbytes, t_contig)
            GL.glUniform3f(self._u_base_color, 0.95, 0.42, 0.56)
            GL.glDrawArrays(GL.GL_POINTS, 0, len(t_contig))

        raw = GL.glReadPixels(
            0, 0, self.width, self.height, GL.GL_BGR, GL.GL_UNSIGNED_BYTE
        )
        img = np.frombuffer(raw, dtype=np.uint8).reshape(self.height, self.width, 3)
        return np.ascontiguousarray(img[::-1])

    def render(self, skin_v: np.ndarray, tongue_v: np.ndarray) -> np.ndarray:
        resp_q: queue.Queue = queue.Queue(maxsize=1)
        self._req_q.put((skin_v, tongue_v, resp_q))
        return resp_q.get()


@Pyro5.api.expose
@Pyro5.api.behavior(instance_mode="single")
class TalkingHeadService:
    def __init__(
        self,
        source_image_path: str,
        steps_override: int = None,
        default_emotion: str = "auto",
        default_intensity: float = 0.85,
    ):
        self.source_image = os.path.abspath(source_image_path) if source_image_path else ""
        self.model_dir = os.environ.get("A2F_MODEL_DIR", "/python/core_models/a2f_v3")
        self.trt_cache_dir = os.environ.get("A2F_TRT_CACHE", "/python/trt_cache")
        os.makedirs(self.trt_cache_dir, exist_ok=True)

        self.target_fps = float(os.environ.get("A2F_TARGET_FPS", "60"))
        self.render_res = int(os.environ.get("A2F_RENDER_RES", "720"))
        self.point_size = float(os.environ.get("A2F_POINT_SIZE", "3.2"))
        self.identity_idx = int(os.environ.get("A2F_IDENTITY_IDX", "0")) % len(IDENTITIES)
        self.identity_name = IDENTITIES[self.identity_idx]
        self.jpeg_quality = int(os.environ.get("DITTO_JPEG_QUALITY", "85"))
        self.diffusion_steps = int(steps_override) if steps_override is not None else 2

        self.default_emotion = default_emotion.lower().strip()
        self.default_intensity = float(np.clip(default_intensity, 0.0, 1.0))

        onnx_path = os.path.join(self.model_dir, "network.onnx")
        if not os.path.isfile(onnx_path):
            raise FileNotFoundError(f"Audio2Face-3D ONNX model not found at: {onnx_path}")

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

        self._load_identity_assets()
        self._init_gpu_buffers()
        self.renderer = HeadlessEGLPointCloudRenderer(
            width=self.render_res,
            height=self.render_res,
            point_size=self.point_size,
        )
        self.lock = threading.Lock()
        self._active_session = None

        # Warm up TensorRT engine deserialization + EGL shader at boot
        print("[A2F-3D] Warming up Blackwell TensorRT IOBinding + EGL pipeline...")
        w_skin, w_tongue, _ = self._run_a2f_window(
            np.zeros(16000, dtype=np.float32),
            self._build_emotion_vector("neutral", 0.0, n_frames=30),
            np.zeros((2, 2, 1, 256), dtype=np.float32),
        )
        _ = self.renderer.render(w_skin[0], w_tongue[0])

        print(
            f"[A2F-3D] Engine Warm & Ready | Identity={self.identity_name} | FPS={self.target_fps} | "
            f"Res={self.render_res}px | JPEG={'TurboJPEG' if _TURBO_JPEG else 'OpenCV'} | IOBinding=CUDA"
        )

    def _load_identity_assets(self) -> None:
        data_path = os.path.join(self.model_dir, f"model_data_{self.identity_name}.npz")
        cfg_path = os.path.join(self.model_dir, f"model_config_{self.identity_name}.json")

        self.model_cfg = {}
        if os.path.isfile(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                raw_cfg = json.load(f)
                self.model_cfg = raw_cfg.get("config", raw_cfg)

        npz = np.load(data_path)
        raw_skin = npz["neutral_skin"].astype(np.float32)
        raw_tongue = npz["neutral_tongue"].astype(np.float32)
        self.lip_open_delta = npz["lip_open_pose_delta"].astype(np.float32)
        self.eye_close_delta = npz["eye_close_pose_delta"].astype(np.float32)

        combined = np.concatenate([raw_skin, raw_tongue], axis=0)
        span = np.max(combined, axis=0) - np.min(combined, axis=0)
        max_dim = float(np.max(span)) if np.max(span) > 1e-6 else 1.0
        center = 0.5 * (np.max(combined, axis=0) + np.min(combined, axis=0))
        scale = 1.35 / max_dim

        self._norm_scale = scale
        self._skin_gain = float(self.model_cfg.get("skin_strength", 1.0)) * scale
        self._tongue_gain = float(self.model_cfg.get("tongue_strength", 1.3)) * scale
        self.norm_skin = np.ascontiguousarray((raw_skin - center) * scale, dtype=np.float32)
        self.norm_tongue = np.ascontiguousarray((raw_tongue - center) * scale, dtype=np.float32)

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
        self._gpu_norm_skin = torch.from_numpy(self.norm_skin).to(dev)
        self._gpu_norm_tongue = torch.from_numpy(self.norm_tongue).to(dev)

    def _normalize_audio_input(
        self, audio_input, default_sr: int = 24000
    ) -> tuple[np.ndarray, int]:
        if isinstance(audio_input, (list, tuple)):
            segments = []
            for item in audio_input:
                if item is not None and len(item) > 0:
                    seg_16k, _ = self._normalize_audio_input(item, default_sr=default_sr)
                    segments.append(seg_16k)
            combined = np.concatenate(segments) if segments else np.zeros(640, dtype=np.float32)
            return np.ascontiguousarray(combined, dtype=np.float32), 16000

        if isinstance(audio_input, np.ndarray):
            speech = audio_input.astype(np.float32)
            sr = default_sr
        elif isinstance(audio_input, (bytes, bytearray, memoryview)):
            raw_bytes = bytes(audio_input)
            try:
                speech, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32")
            except Exception:
                speech = np.frombuffer(raw_bytes, dtype=np.float32).copy()
                sr = default_sr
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
        return np.ascontiguousarray(
            librosa.resample(speech, orig_sr=sr, target_sr=16000), dtype=np.float32
        )

    def _infer_prosody_emotion(self, speech_16k: np.ndarray) -> str:
        if len(speech_16k) < 640:
            return "neutral"
        rms = librosa.feature.rms(y=speech_16k, frame_length=512, hop_length=160)[0]
        mean_rms = float(np.mean(rms))
        crest = float(np.percentile(rms, 95) / (mean_rms + 1e-6))
        centroid = float(np.mean(librosa.feature.spectral_centroid(y=speech_16k, sr=16000, n_fft=512, hop_length=160)[0]))
        zcr = float(np.mean(librosa.feature.zero_crossing_rate(y=speech_16k, frame_length=512, hop_length=160)[0]))

        arousal = float(np.clip((mean_rms - 0.04) / 0.14, 0.0, 1.0))
        brightness = float(np.clip((centroid - 1300.0) / 1400.0, 0.0, 1.0))
        scores = {
            "joy": arousal * brightness * 0.85,
            "amazement": max(0.0, (crest - 1.8) * 0.45) * brightness,
            "anger": arousal * max(0.0, (zcr - 0.08) * 4.5) * (1.0 - brightness * 0.5),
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
        """
        Returns (skin_verts_30x24002x3, tongue_verts_30x5602x3, next_latents)
        already scaled & added to neutral geometry in normalized EGL NDC space.
        """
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

            center = self._gpu_pred[0, 15:45, :]
            skin_v = (
                self._gpu_norm_skin.unsqueeze(0)
                + center[:, :SKIN_FLOATS].view(30, SKIN_VERTS, 3) * self._skin_gain
            )
            tongue_v = (
                self._gpu_norm_tongue.unsqueeze(0)
                + center[:, SKIN_FLOATS : SKIN_FLOATS + TONGUE_FLOATS].view(30, TONGUE_VERTS, 3)
                * self._tongue_gain
            )
            return (
                skin_v.cpu().numpy(),
                tongue_v.cpu().numpy(),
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
        center = prediction[0, 15:45, :]
        skin_v = self.norm_skin[None] + center[:, :SKIN_FLOATS].reshape(30, SKIN_VERTS, 3) * self._skin_gain
        tongue_v = (
            self.norm_tongue[None]
            + center[:, SKIN_FLOATS : SKIN_FLOATS + TONGUE_FLOATS].reshape(30, TONGUE_VERTS, 3)
            * self._tongue_gain
        )
        return skin_v, tongue_v, output_latents

    @Pyro5.api.expose
    def set_emotion(
        self, emotion: str = "auto", intensity: float = 0.85
    ) -> dict:
        self.default_emotion = str(emotion).lower().strip()
        self.default_intensity = float(np.clip(intensity, 0.0, 1.0))
        return {"emotion": self.default_emotion, "intensity": self.default_intensity}

    @Pyro5.api.expose
    def convert2face(
        self,
        audio_data,
        emotion: str = None,
        intensity: float = None,
        crop_scale: float = 2.3,
        overlap_v2: int = 10,
        prebuffer_frames: int = 15,
    ):
        speech_16k, _ = self._normalize_audio_input(audio_data, default_sr=24000)
        target_emo = (emotion if emotion is not None else self.default_emotion).lower().strip()
        if target_emo == "auto":
            target_emo = self._infer_prosody_emotion(speech_16k)
        prebuf_sec = float(prebuffer_frames) / max(1.0, self.target_fps)
        sid = self.start_session(
            emotion=target_emo,
            crop_scale=crop_scale,
            prebuffer_seconds=prebuf_sec,
        )
        try:
            self.push_audio_chunk(sid, speech_16k.tobytes(), sample_rate=16000, is_last=True)
            yield from self.stream_session_frames(sid, preroll_timeout=15.0, batch_size=1)
        finally:
            self.abort_session(sid)

    @Pyro5.api.expose
    def start_session(
        self,
        emotion: str = "neutral",
        crop_scale: float = 2.3,
        prebuffer_seconds: float = 0.6,
    ) -> str:
        clamped_sec = float(np.clip(prebuffer_seconds, 0.0, 4.0))
        prebuffer_frames = max(1, int(round(clamped_sec * self.target_fps)))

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
            # Exact 15-frame (0.25s = 4000 samples @ 16kHz) left-truncate pad -> zero A/V lag
            "window_buf": np.zeros(4000, dtype=np.float32),
            "latents": np.zeros((2, 2, 1, 256), dtype=np.float32),
            "frame_idx": 0,
            "worker_error": [],
        }
        return session_id

    @Pyro5.api.expose
    def push_audio_chunk(
        self,
        session_id: str,
        audio_chunk_bytes: bytes,
        sample_rate: int = 24000,
        is_last: bool = False,
    ) -> bool:
        sess = self._active_session
        if not sess or sess["id"] != session_id or sess["closed"].is_set():
            return False

        window_len = 16000
        stride_len = 8000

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

                while sess["window_buf"].size >= window_len:
                    win = np.ascontiguousarray(sess["window_buf"][:window_len], dtype=np.float32)
                    sess["window_buf"] = sess["window_buf"][stride_len:]
                    skin_v, tongue_v, sess["latents"] = self._run_a2f_window(
                        win, emo_vec, sess["latents"]
                    )
                    self._render_and_enqueue(sess, skin_v, tongue_v)

                if is_last:
                    total_expected = int(
                        np.ceil(sess["pcm_all"].size * self.target_fps / 16000.0)
                    )
                    while sess["frame_idx"] < total_expected:
                        if sess["window_buf"].size < window_len:
                            pad = np.zeros(window_len - sess["window_buf"].size, dtype=np.float32)
                            win = np.ascontiguousarray(
                                np.concatenate([sess["window_buf"], pad]), dtype=np.float32
                            )
                            sess["window_buf"] = np.zeros(0, dtype=np.float32)
                        else:
                            win = np.ascontiguousarray(sess["window_buf"][:window_len], dtype=np.float32)
                            sess["window_buf"] = sess["window_buf"][stride_len:]
                        skin_v, tongue_v, sess["latents"] = self._run_a2f_window(
                            win, emo_vec, sess["latents"]
                        )
                        self._render_and_enqueue(
                            sess, skin_v, tongue_v, max_frame_idx=total_expected
                        )

                    sess["encoded_queue"].put(None)
                    sess["prebuffer_ready"].set()
            return True
        except Exception as exc:
            sess["worker_error"].append(exc)
            self.abort_session(session_id)
            raise RuntimeError(f"push_audio_chunk failed ({type(exc).__name__}): {exc}") from None

    def _render_and_enqueue(
        self,
        sess: dict,
        skin_verts_seq: np.ndarray,
        tongue_verts_seq: np.ndarray,
        max_frame_idx: int = None,
    ):
        native_frames = skin_verts_seq.shape[0]
        step = 60.0 / self.target_fps
        cursor = 0.0
        while int(round(cursor)) < native_frames:
            if max_frame_idx is not None and sess["frame_idx"] >= max_frame_idx:
                break
            src_idx = int(round(cursor))
            frame_bgr = self.renderer.render(skin_verts_seq[src_idx], tongue_verts_seq[src_idx])
            jpeg_bytes = _encode_jpeg(frame_bgr, self.jpeg_quality)
            pcm_bytes = self._slice_audio_for_frame(sess["pcm_all"], sess["frame_idx"])

            sess["encoded_queue"].put((jpeg_bytes, pcm_bytes, sess["frame_idx"]))
            sess["frame_idx"] += 1
            if sess["frame_idx"] >= sess["prebuffer_frames"]:
                sess["prebuffer_ready"].set()
            cursor += step

    @Pyro5.api.expose
    def stream_session_frames(
        self,
        session_id: str,
        preroll_timeout: float = 15.0,
        batch_size: int = 1,
    ):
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
    import time

    parser = argparse.ArgumentParser(description="Audio2Face-3D Drop-in Pyro5 Server")
    parser.add_argument("--image", default="", help="Optional source mesh/image path (signature parity)")
    parser.add_argument("--host", default=os.environ.get("PYRO_HOST", "172.31.2.221"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("A2F_PYRO_PORT", "9110")))
    parser.add_argument("--ns-host", default=os.environ.get("PYRO_NS_HOST", "172.31.2.221"))
    parser.add_argument("--ns-port", type=int, default=int(os.environ.get("PYRO_NS_PORT", "9090")))
    parser.add_argument("--name", default=os.environ.get("A2F_PYRO_NAME", "delores.talking_head"))
    parser.add_argument("--test", action="store_true", help="Run a 2s local 60 FPS benchmark and exit")
    args = parser.parse_args()

    service = TalkingHeadService(source_image_path=args.image)
    if args.test:
        t = np.arange(32000, dtype=np.float32) / 16000.0
        pcm = (0.18 * np.sin(2 * np.pi * 180 * t) + 0.10 * np.sin(2 * np.pi * 720 * t)).astype(np.float32)
        for run_idx in (1, 2):
            sid = service.start_session(emotion="joy", prebuffer_seconds=0.2)
            t0 = time.perf_counter()
            service.push_audio_chunk(sid, pcm.tobytes(), sample_rate=16000, is_last=True)
            frames = list(service.stream_session_frames(sid))
            dt = time.perf_counter() - t0
            print(
                f"[Run {run_idx}] {len(frames)} frames (2.0s audio) in {dt:.3f}s "
                f"({len(frames)/max(dt, 1e-6):.1f} FPS) | f0={len(frames[0][0])}B JPEG"
            )
            if run_idx == 2:
                open("/tmp/a2f_v2_frame0.jpg", "wb").write(frames[0][0])
                open("/tmp/a2f_v2_frame60.jpg", "wb").write(frames[min(60, len(frames)-1)][0])
        if torch.cuda.is_available():
            alloc = torch.cuda.memory_allocated() / 1e6
            resv = torch.cuda.memory_reserved() / 1e6
            print(f"[VRAM] Torch allocated={alloc:.0f} MB, reserved={resv:.0f} MB")
        sys.exit(0)

    daemon = Pyro5.server.Daemon(host=args.host, port=args.port)
    uri = daemon.register(service)
    ns = Pyro5.core.locate_ns(host=args.ns_host, port=args.ns_port)
    ns.register(args.name, uri)
    print(f"[A2F-3D] Registered '{args.name}' -> {uri}")
    daemon.requestLoop()
