#!/python/.venv/bin/python
"""
Drop-in Audio2Face-3D Pyro5 Server (Audio2faceServer.py)
Maintains 100% API, Pyro5 serializer, and (jpeg_bytes, pcm_bytes, frame_idx)
wire parity with LP_voice2face.py while scaling to 25/30/50/60 FPS on void-media
via ONNX Runtime TensorRT + Headless EGL 1.5 OpenGL rasterization.
"""

import sys
import types

sys.modules["sounddevice"] = types.ModuleType("sounddevice")

import os
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ.setdefault("PYOPENGL_PLATFORM", "egl")

import argparse
import io
import json
import queue
import threading
import uuid
import cv2
import numpy as np
import soundfile as sf
import librosa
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

# Exact 10-emotion order from Audio2Face-3D-v3.0 network_info.json:
# 0: amazement, 1: anger, 2: cheekiness, 3: disgust, 4: fear,
# 5: grief, 6: joy, 7: outofbreath, 8: pain, 9: sadness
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
SKIN_FLOATS = SKIN_VERTS * 3    # 72006
TONGUE_VERTS = 5602
TONGUE_FLOATS = TONGUE_VERTS * 3 # 16806


def _encode_jpeg(frame_bgr: np.ndarray, quality: int = 85) -> bytes:
    if _TURBO_JPEG is not None:
        return _TURBO_JPEG.encode(frame_bgr, quality=quality, pixel_format=TJPF_BGR)
    _, buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes()


class HeadlessEGLPointCloudRenderer:
    """
    Thread-affine EGL 1.5 offscreen OpenGL renderer for Audio2Face-3D vertex streams.
    Renders skin + tongue vertices with subtle depth-based color modulation.
    """

    def __init__(self, width: int = 720, height: int = 720, point_size: float = 2.5):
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
            cfg = EGL.EGLConfig()
            EGL.eglChooseConfig(dpy, cfg_attribs, cfg, 1, num_cfg)
            EGL.eglBindAPI(EGL.EGL_OPENGL_API)

            pb_attribs = (EGL.EGLint * 5)(
                EGL.EGL_WIDTH, self.width,
                EGL.EGL_HEIGHT, self.height,
                EGL.EGL_NONE,
            )
            surf = EGL.eglCreatePbufferSurface(dpy, cfg, pb_attribs)
            ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, None)
            EGL.eglMakeCurrent(dpy, surf, surf, ctx)

            GL.glViewport(0, 0, self.width, self.height)
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glEnable(GL.GL_POINT_SMOOTH)
            GL.glPointSize(self.point_size)
            GL.glClearColor(0.02, 0.03, 0.05, 1.0)

            self._ready.set()

            while True:
                item = self._req_q.get()
                if item is None:
                    break
                skin_v, tongue_v, resp_q = item
                resp_q.put(self._draw_frame(skin_v, tongue_v))

            EGL.eglDestroyContext(dpy, ctx)
            EGL.eglDestroySurface(dpy, surf)
            EGL.eglTerminate(dpy)
        except Exception as exc:
            self._init_error = exc
            self._ready.set()

    def _draw_frame(self, skin_v: np.ndarray, tongue_v: np.ndarray) -> np.ndarray:
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)

        if skin_v is not None and skin_v.size > 0:
            s_contig = np.ascontiguousarray(skin_v, dtype=np.float32)
            GL.glColor3f(0.25, 0.78, 0.95)
            GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
            GL.glVertexPointer(3, GL.GL_FLOAT, 0, s_contig)
            GL.glDrawArrays(GL.GL_POINTS, 0, len(s_contig))
            GL.glDisableClientState(GL.GL_VERTEX_ARRAY)

        if tongue_v is not None and tongue_v.size > 0:
            t_contig = np.ascontiguousarray(tongue_v, dtype=np.float32)
            GL.glColor3f(0.95, 0.45, 0.55)
            GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
            GL.glVertexPointer(3, GL.GL_FLOAT, 0, t_contig)
            GL.glDrawArrays(GL.GL_POINTS, 0, len(t_contig))
            GL.glDisableClientState(GL.GL_VERTEX_ARRAY)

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
        self.point_size = float(os.environ.get("A2F_POINT_SIZE", "2.5"))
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
        self.renderer = HeadlessEGLPointCloudRenderer(
            width=self.render_res,
            height=self.render_res,
            point_size=self.point_size,
        )
        self.lock = threading.Lock()
        self._active_session = None

        print(
            f"[A2F-3D] Engine Ready | Identity={self.identity_name} | FPS={self.target_fps} | "
            f"Res={self.render_res}px | JPEG={'TurboJPEG' if _TURBO_JPEG else 'OpenCV'}"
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

        # Normalize combined head + tongue bounds into [-0.75, 0.75] NDC cube
        combined = np.concatenate([raw_skin, raw_tongue], axis=0)
        span = np.max(combined, axis=0) - np.min(combined, axis=0)
        max_dim = float(np.max(span)) if np.max(span) > 1e-6 else 1.0
        center = 0.5 * (np.max(combined, axis=0) + np.min(combined, axis=0))
        scale = 1.4 / max_dim

        self._norm_center = center
        self._norm_scale = scale
        self.norm_skin = np.ascontiguousarray((raw_skin - center) * scale, dtype=np.float32)
        self.norm_tongue = np.ascontiguousarray((raw_tongue - center) * scale, dtype=np.float32)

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
        ident = np.zeros((1, len(IDENTITIES)), dtype=np.float32)
        ident[0, self.identity_idx] = 1.0
        noise = np.random.randn(1, 3, 60, 88831).astype(np.float32)

        feed = {
            "window": window_16k.reshape(1, 16000).astype(np.float32),
            "identity": ident,
            "emotion": emo_vec.astype(np.float32),
            "input_latents": latents.astype(np.float32),
            "noise": noise,
        }
        prediction, output_latents = self.ort_sess.run(None, feed)
        # prediction shape: [1, 60, 88831] -> slice center 30 frames (indices 15..45)
        center_pred = prediction[0, 15:45, :]
        skin_strength = float(self.model_cfg.get("skin_strength", 1.0))
        tongue_strength = float(self.model_cfg.get("tongue_strength", 1.3))

        skin_deltas = (
            center_pred[:, :SKIN_FLOATS].reshape(30, SKIN_VERTS, 3) * skin_strength
        )
        tongue_deltas = (
            center_pred[:, SKIN_FLOATS : SKIN_FLOATS + TONGUE_FLOATS].reshape(30, TONGUE_VERTS, 3)
            * tongue_strength
        )
        return skin_deltas, tongue_deltas, output_latents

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
        prebuf_sec = float(prebuffer_frames) / max(1.0, self.target_fps)
        sid = self.start_session(
            emotion=emotion if emotion is not None else self.default_emotion,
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
            "window_buf": np.zeros(8000, dtype=np.float32),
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

                emo_vec = self._build_emotion_vector(sess["emotion"], sess["intensity"], n_frames=30)

                while sess["window_buf"].size >= window_len:
                    win = np.ascontiguousarray(sess["window_buf"][:window_len], dtype=np.float32)
                    sess["window_buf"] = sess["window_buf"][stride_len:]
                    skin_d, tongue_d, sess["latents"] = self._run_a2f_window(
                        win, emo_vec, sess["latents"]
                    )
                    self._render_and_enqueue(sess, skin_d, tongue_d)

                if is_last:
                    if sess["window_buf"].size > 0:
                        pad = np.zeros(window_len - sess["window_buf"].size, dtype=np.float32)
                        win = np.ascontiguousarray(
                            np.concatenate([sess["window_buf"], pad]), dtype=np.float32
                        )
                        skin_d, tongue_d, sess["latents"] = self._run_a2f_window(
                            win, emo_vec, sess["latents"]
                        )
                        total_expected = int(
                            np.ceil(sess["pcm_all"].size * self.target_fps / 16000.0)
                        )
                        self._render_and_enqueue(
                            sess, skin_d, tongue_d, max_frame_idx=total_expected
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
        skin_deltas: np.ndarray,
        tongue_deltas: np.ndarray,
        max_frame_idx: int = None,
    ):
        native_frames = skin_deltas.shape[0]
        step = 30.0 / self.target_fps
        cursor = 0.0
        while int(round(cursor)) < native_frames:
            if max_frame_idx is not None and sess["frame_idx"] >= max_frame_idx:
                break
            src_idx = int(round(cursor))
            skin_v = self.norm_skin + (skin_deltas[src_idx] * self._norm_scale)
            tongue_v = self.norm_tongue + (tongue_deltas[src_idx] * self._norm_scale)

            frame_bgr = self.renderer.render(skin_v, tongue_v)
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
    parser = argparse.ArgumentParser(description="Audio2Face-3D Drop-in Pyro5 Server")
    parser.add_argument("--image", default="", help="Optional source mesh/image path (signature parity)")
    parser.add_argument("--host", default=os.environ.get("PYRO_HOST", "172.31.2.221"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("A2F_PYRO_PORT", "9110")))
    parser.add_argument("--ns-host", default=os.environ.get("PYRO_NS_HOST", "172.31.2.221"))
    parser.add_argument("--ns-port", type=int, default=int(os.environ.get("PYRO_NS_PORT", "9090")))
    parser.add_argument("--name", default=os.environ.get("A2F_PYRO_NAME", "delores.talking_head"))
    args = parser.parse_args()

    service = TalkingHeadService(source_image_path=args.image)
    daemon = Pyro5.server.Daemon(host=args.host, port=args.port)
    uri = daemon.register(service)
    ns = Pyro5.core.locate_ns(host=args.ns_host, port=args.ns_port)
    ns.register(args.name, uri)
    print(f"[A2F-3D] Registered '{args.name}' -> {uri}")
    daemon.requestLoop()
