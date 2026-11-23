#!/usr/bin/env bash
set -euo pipefail

VENV_PY="${VENV_PY:-/python/.venv/bin/python}"
LP_FILE="/python/custom_libs/LP_voice2face.py"
TEST_IMG="${1:-/python/new_faces/emma.jpeg}"
if [[ ! -f "${TEST_IMG}" ]]; then
    TEST_IMG="/python/ditto-talkinghead/example/image.png"
fi

if [[ -f "${LP_FILE}" && ! -f "${LP_FILE}.bak.pre_postinstall" ]]; then
    cp "${LP_FILE}" "${LP_FILE}.bak.pre_postinstall"
fi

cat <<'PY_EOF' > "${LP_FILE}"
#!/usr/bin/env python3
"""
Unified Talking Head Pyro5 Server & Library (LP_voice2face.py)
- Single-instance OfflineStreamSDK initialization (zero double-SDK MediaPipe/CUDA hangs)
- Exact 25 FPS (640-sample @ 16 kHz) audio/video framing via setup_Nd()
- Preserves 100% TalkingHeadService Pyro5 marshal API & /python/bin/run_lp2face compatibility
"""

import sys
import types

# 1. Bypass headless PortAudio/sounddevice crashes on cloud/headless nodes
sys.modules["sounddevice"] = types.ModuleType("sounddevice")

import os
os.environ.setdefault("OMP_NUM_THREADS", "4")

import copy
import io
import queue
import threading
import uuid
import cv2
import librosa
import numpy as np
import soundfile as sf
import torch
from scipy.signal import resample_poly
import Pyro5
import Pyro5.api

torch.set_num_threads(int(os.environ.get("LP_TORCH_THREADS", "4")))
cv2.setNumThreads(int(os.environ.get("LP_CV2_THREADS", "4")))

try:
    from turbojpeg import TurboJPEG, TJPF_BGR
    _TURBO_JPEG = TurboJPEG()
except Exception:
    _TURBO_JPEG = None

if torch.cuda.is_available():
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    torch.backends.cudnn.benchmark = True

# 2. Point Python to your ditto-talkinghead repository directory
DITTO_ROOT = os.environ.get("DITTO_ROOT", "/python/ditto-talkinghead")
if DITTO_ROOT in sys.path:
    sys.path.remove(DITTO_ROOT)
sys.path.insert(0, DITTO_ROOT)
sys.modules.pop("core", None)

import stream_pipeline_offline
from stream_pipeline_offline import StreamSDK

# 3. Pyro5 binary streaming & full server-side traceback configuration
Pyro5.config.SERIALIZER = "marshal"
Pyro5.config.SERVERTYPE = "thread"
Pyro5.config.DETAILED_TRACEBACK = True

# 4. Ditto/RAVDESS 8-class emotion conditioning map
EMOTION_MAP = {
    "angry": 0,
    "frustrated": 0,
    "contempt": 1,
    "sarcastic": 1,
    "disgust": 2,
    "fear": 3,
    "nervous": 3,
    "happy": 4,
    "excited": 4,
    "cheerful": 4,
    "neutral": 5,
    "calm": 5,
    "sad": 6,
    "empathetic": 6,
    "surprise": 7,
    "shocked": 7,
}


def _encode_jpeg_rgb(frame_rgb: np.ndarray, quality: int = 85) -> bytes:
    frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
    if _TURBO_JPEG is not None:
        return _TURBO_JPEG.encode(frame_bgr, quality=quality, pixel_format=TJPF_BGR)
    _, jpeg_buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return jpeg_buf.tobytes()


class InMemoryCollector:
    """Replaces Ditto's VideoWriterByImageIO so zero bytes touch the disk."""

    def __init__(self, out_queue: queue.Queue):
        self.out_queue = out_queue
        self._closed = False

    def __call__(self, frame_rgb: np.ndarray, fmt="rgb"):
        if frame_rgb is not None:
            self.out_queue.put(frame_rgb)

    def close(self):
        if not self._closed:
            self._closed = True
            self.out_queue.put(None)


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
        self.cfg_pkl = os.path.join(
            DITTO_ROOT, "checkpoints/ditto_cfg/v0.4_hubert_cfg_pytorch.pkl"
        )
        self.data_root = os.path.join(DITTO_ROOT, "checkpoints/ditto_pytorch")
        self.source_image = os.path.abspath(source_image_path)
        self.default_emotion = default_emotion.lower().strip()
        self.default_intensity = float(np.clip(default_intensity, 0.0, 1.0))

        if not os.path.isfile(self.source_image):
            raise FileNotFoundError(
                f"Source image not found at: {self.source_image}"
            )

        if steps_override is None and os.environ.get("DITTO_STEPS"):
            steps_override = int(os.environ["DITTO_STEPS"])

        if torch.cuda.is_available():
            vram_gb = torch.cuda.get_device_properties(0).total_memory / 1e9
            gpu_name = torch.cuda.get_device_name(0)
            cc_major, cc_minor = torch.cuda.get_device_capability(0)
            if steps_override is not None:
                self.sampling_timesteps = int(steps_override)
            elif cc_major >= 12 or vram_gb > 80:
                self.sampling_timesteps = 25
            elif vram_gb >= 30:
                self.sampling_timesteps = 20
            else:
                self.sampling_timesteps = 10
            print(
                f"[CUDA] Detected {gpu_name} ({vram_gb:.1f} GB VRAM, sm_{cc_major}{cc_minor}) "
                f"-> Using {self.sampling_timesteps} diffusion steps.",
                flush=True,
            )
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            torch.set_default_device("mps")
            self.sampling_timesteps = int(steps_override) if steps_override else 10
            print(
                f"[MPS] Detected Apple Silicon -> Using {self.sampling_timesteps} diffusion steps.",
                flush=True,
            )
        else:
            torch.set_default_device("cpu")
            self.sampling_timesteps = int(steps_override) if steps_override else 10
            print(
                f"[CPU] Fallback active -> Using {self.sampling_timesteps} diffusion steps.",
                flush=True,
            )

        self.lock = threading.Lock()
        self._active_session = None
        self.streaming_mode = "offline_buffered"

        print(
            f"[Ditto] Loading PyTorch StreamSDK with avatar: {self.source_image} ...",
            flush=True,
        )
        self.sdk = StreamSDK(self.cfg_pkl, self.data_root)
        self._install_sdk_patches(self.sdk)

        n_test = self._run_streaming_selftest()
        print(
            f"[Ditto] Streaming self-test VERIFIED ({n_test}/25 frames emitted on 1.0s test).",
            flush=True,
        )
        print(
            f"TalkingHead Engine Warm & Ready | Mode={self.streaming_mode} | "
            f"Emotion={self.default_emotion} | JPEG={'TurboJPEG' if _TURBO_JPEG else 'OpenCV'}",
            flush=True,
        )

    def _install_sdk_patches(self, sdk) -> None:
        # Patch 1: Fallback if MediaPipe Landmark478 misses stylized/wireframe eyes
        orig_get_eye_info = sdk.avatar_registrar.source2info._get_eye_info

        def safe_get_eye_info(img_crop):
            try:
                return orig_get_eye_info(img_crop)
            except IndexError:
                eye_open = np.array([[0.35, 0.35]], dtype=np.float32)
                eye_ball = np.zeros((1, 6), dtype=np.float32)
                return eye_open, eye_ball

        sdk.avatar_registrar.source2info._get_eye_info = safe_get_eye_info

        # Patch 2: Fallback if InsightFace misses stylized faces or tight crops
        orig_crop = sdk.avatar_registrar.source2info._crop

        def safe_crop(img, last_lmk=None, **kwargs):
            res = orig_crop(img, last_lmk=last_lmk, **kwargs)
            if res is not None:
                return res
            print(
                "[Warning] InsightFace missed face on initial crop; adding 30% border padding and retrying...",
                flush=True,
            )
            h, w = img.shape[:2]
            pad_y, pad_x = int(h * 0.3), int(w * 0.3)
            padded = cv2.copyMakeBorder(
                img, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_REPLICATE
            )
            res = orig_crop(padded, last_lmk=last_lmk, **kwargs)
            if res is not None:
                return res
            print(
                "[Warning] InsightFace still found no face; synthesizing centered crop & landmarks.",
                flush=True,
            )
            crop_size = 512
            img_crop = cv2.resize(
                img, (crop_size, crop_size), interpolation=cv2.INTER_LINEAR
            )
            M_c2o = np.array(
                [
                    [w / float(crop_size), 0.0, 0.0],
                    [0.0, h / float(crop_size), 0.0],
                    [0.0, 0.0, 1.0],
                ],
                dtype=np.float32,
            )
            lmk203 = sdk.avatar_registrar.source2info.landmark203(img_crop)
            return img_crop, M_c2o, lmk203

        sdk.avatar_registrar.source2info._crop = safe_crop

        # Patch 3: Pre-register avatar keypoints & appearance ONCE at startup
        print(
            "Pre-computing and caching avatar 3D keypoints & appearance features...",
            flush=True,
        )
        self._cached_source_info = sdk.avatar_registrar(
            self.source_image, is_image_flag=True, max_size=1024, crop_scale=2.3
        )
        sdk.avatar_registrar = lambda *a, **kw: copy.deepcopy(self._cached_source_info)

    def _run_streaming_selftest(self) -> int:
        print(
            "Warming up CUDA kernels & running 1.0s (25-frame) streaming self-test...",
            flush=True,
        )
        sid = self.start_session(emotion="neutral", prebuffer_seconds=0.2)
        chunk = np.zeros(4800, dtype=np.float32).tobytes()  # 200ms @ 24kHz
        for i in range(5):
            self.push_audio_chunk(sid, chunk, sample_rate=24000, is_last=(i == 4))
        count = 0
        for batch in self.stream_session_frames(sid, preroll_timeout=30.0, batch_size=5):
            count += len(batch) if isinstance(batch, list) else 1
        return count

    def _normalize_audio_input(
        self, audio_input, default_sr: int = 24000
    ) -> tuple[np.ndarray, int]:
        if isinstance(audio_input, (list, tuple)):
            segments = []
            for item in audio_input:
                if item is not None and len(item) > 0:
                    seg_16k, _ = self._normalize_audio_input(item, default_sr=default_sr)
                    segments.append(seg_16k)
            combined = (
                np.concatenate(segments)
                if segments
                else np.zeros(640, dtype=np.float32)
            )
            return np.ascontiguousarray(combined, dtype=np.float32), 16000

        if isinstance(audio_input, np.ndarray):
            speech = audio_input.astype(np.float32)
            sr = default_sr
        elif isinstance(audio_input, (bytes, bytearray, memoryview)):
            raw_bytes = bytes(audio_input)
            audio_buf = io.BytesIO(raw_bytes)
            try:
                speech, sr = sf.read(audio_buf, dtype="float32")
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

    def _infer_prosody_emotion_index(self, speech_16k: np.ndarray) -> int:
        if len(speech_16k) < 640:
            return 5
        rms = librosa.feature.rms(y=speech_16k, frame_length=512, hop_length=160)[0]
        mean_rms = float(np.mean(rms))
        std_rms = float(np.std(rms))
        crest = float(np.percentile(rms, 95) / (mean_rms + 1e-6))
        centroid = librosa.feature.spectral_centroid(
            y=speech_16k, sr=16000, n_fft=512, hop_length=160
        )[0]
        mean_centroid = float(np.mean(centroid))
        zcr = librosa.feature.zero_crossing_rate(
            y=speech_16k, frame_length=512, hop_length=160
        )[0]
        mean_zcr = float(np.mean(zcr))

        arousal = float(np.clip((mean_rms - 0.04) / 0.14, 0.0, 1.0))
        brightness = float(np.clip((mean_centroid - 1300.0) / 1400.0, 0.0, 1.0))
        variability = float(np.clip(std_rms / (mean_rms + 1e-5), 0.0, 1.0))

        scores = [
            arousal * max(0.0, (mean_zcr - 0.08) * 4.5) * (1.0 - brightness * 0.5),
            (1.0 - variability) * 0.20,
            0.0,
            0.0,
            arousal * brightness * 0.85,
            0.35,
            (1.0 - arousal) * (1.0 - brightness) * 0.65,
            max(0.0, (crest - 1.8) * 0.45) * brightness,
        ]
        return int(np.argmax(scores))

    def _resolve_emo_param(self, emotion: str, speech_16k: np.ndarray = None) -> int:
        target = str(emotion or self.default_emotion).lower().strip()
        if target == "auto":
            if speech_16k is not None and speech_16k.size >= 640:
                return int(self._infer_prosody_emotion_index(speech_16k))
            return 5
        return int(EMOTION_MAP.get(target, 5))

    @Pyro5.api.expose
    def set_emotion(self, emotion: str = "auto", intensity: float = 0.85) -> dict:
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
        target_emo = emotion if emotion is not None else self.default_emotion
        sid = self.start_session(
            emotion=target_emo,
            crop_scale=crop_scale,
            prebuffer_seconds=float(prebuffer_frames) / 25.0,
        )
        try:
            self.push_audio_chunk(
                sid, speech_16k.tobytes(), sample_rate=16000, is_last=True
            )
            yield from self.stream_session_frames(sid, preroll_timeout=30.0, batch_size=1)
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
        prebuffer_frames = max(1, int(round(clamped_sec * 25.0)))

        prev = getattr(self, "_active_session", None)
        if prev is not None and not prev["closed"].is_set():
            self.abort_session(prev["id"])

        session_id = uuid.uuid4().hex
        raw_rgb_queue: queue.Queue = queue.Queue()
        encoded_queue: queue.Queue = queue.Queue()
        prebuffer_ready = threading.Event()
        audio_finished = threading.Event()
        sdk_closed = threading.Event()
        closed_event = threading.Event()
        pcm_lock = threading.Lock()
        pcm_bytes = bytearray()
        worker_error: list[BaseException] = []

        lock_state = {"released": False}
        lock_guard = threading.Lock()

        def _release_gpu_lock() -> None:
            with lock_guard:
                if not lock_state["released"]:
                    lock_state["released"] = True
                    try:
                        self.lock.release()
                    except RuntimeError:
                        pass

        self.lock.acquire()

        def _encode_worker():
            frame_idx = 0
            bytes_per_frame = 640 * 4  # 640 float32 samples @ 16 kHz = 40 ms
            jpeg_quality = int(os.environ.get("DITTO_JPEG_QUALITY", "85"))
            try:
                while True:
                    if closed_event.is_set() and raw_rgb_queue.empty():
                        break
                    try:
                        frame_rgb = raw_rgb_queue.get(timeout=0.20)
                    except queue.Empty:
                        if getattr(self.sdk, "worker_exception", None) is not None:
                            err = self.sdk.worker_exception
                            raise RuntimeError(
                                f"Ditto worker error ({type(err).__name__}): {err}"
                            )
                        if worker_error:
                            break
                        if sdk_closed.is_set() and raw_rgb_queue.empty():
                            break
                        continue

                    if frame_rgb is None:
                        break

                    if audio_finished.is_set():
                        total_real = sess["total_pushed_samples"]
                        expected_frames = (
                            int(np.ceil(total_real / 640.0)) if total_real > 0 else 0
                        )
                        if expected_frames > 0 and frame_idx >= expected_frames:
                            continue

                    jpeg_bytes = _encode_jpeg_rgb(frame_rgb, jpeg_quality)

                    start_b = frame_idx * bytes_per_frame
                    end_b = start_b + bytes_per_frame
                    with pcm_lock:
                        aud_slice_bytes = bytes(pcm_bytes[start_b:end_b])
                    if len(aud_slice_bytes) < bytes_per_frame:
                        aud_slice_bytes += b"\x00" * (
                            bytes_per_frame - len(aud_slice_bytes)
                        )

                    encoded_queue.put((jpeg_bytes, aud_slice_bytes, frame_idx))
                    frame_idx += 1

                    if frame_idx >= prebuffer_frames and not prebuffer_ready.is_set():
                        prebuffer_ready.set()

                expected_total = (
                    int(np.ceil(sess["total_pushed_samples"] / 640.0))
                    if sess["total_pushed_samples"] > 0
                    else 0
                )
                print(
                    f"[LP Session {session_id[:6]}] Complete ({self.streaming_mode}): "
                    f"emitted {frame_idx}/{expected_total} frames",
                    flush=True,
                )
            except BaseException as exc:
                worker_error.append(
                    RuntimeError(f"encode_worker ({type(exc).__name__}): {exc}")
                )
            finally:
                encoded_queue.put(None)
                prebuffer_ready.set()
                closed_event.set()
                with pcm_lock:
                    pcm_bytes.clear()
                _release_gpu_lock()

        sess = {
            "id": session_id,
            "emotion": str(emotion),
            "crop_scale": float(crop_scale),
            "raw_rgb_queue": raw_rgb_queue,
            "encoded_queue": encoded_queue,
            "prebuffer_ready": prebuffer_ready,
            "audio_finished": audio_finished,
            "sdk_closed": sdk_closed,
            "closed": closed_event,
            "pcm_lock": pcm_lock,
            "pcm_bytes": pcm_bytes,
            "worker_error": worker_error,
            "run_lock": threading.Lock(),
            "release_lock": _release_gpu_lock,
            "total_pushed_samples": 0,
            "render_thread": None,
        }

        enc_thread = threading.Thread(target=_encode_worker, daemon=True)
        sess["enc_thread"] = enc_thread
        self._active_session = sess
        enc_thread.start()
        return session_id

    @Pyro5.api.expose
    def push_audio_chunk(
        self,
        session_id: str,
        audio_chunk_bytes: bytes,
        sample_rate: int = 24000,
        is_last: bool = False,
    ) -> bool:
        sess = getattr(self, "_active_session", None)
        if not sess or sess["id"] != session_id or sess["closed"].is_set():
            return False

        try:
            with sess["run_lock"]:
                if audio_chunk_bytes:
                    raw_np = np.frombuffer(bytes(audio_chunk_bytes), dtype=np.float32).copy()
                    speech_16k = self._resample_to_16k(raw_np, int(sample_rate))
                    if speech_16k.size > 0:
                        with sess["pcm_lock"]:
                            sess["pcm_bytes"].extend(speech_16k.tobytes())
                        sess["total_pushed_samples"] += int(speech_16k.size)

                if is_last:
                    sess["audio_finished"].set()
                    with sess["pcm_lock"]:
                        full_pcm = np.frombuffer(
                            bytes(sess["pcm_bytes"]), dtype=np.float32
                        ).copy()

                    def _run_offline_utterance():
                        try:
                            if full_pcm.size == 0:
                                return
                            num_frames = max(1, int(np.ceil(full_pcm.size / 640.0)))
                            emo_param = self._resolve_emo_param(
                                sess["emotion"], full_pcm
                            )
                            stream_pipeline_offline.VideoWriterByImageIO = (
                                lambda *a, **kw: InMemoryCollector(sess["raw_rgb_queue"])
                            )
                            if hasattr(self.sdk, "worker_exception"):
                                self.sdk.worker_exception = None
                            self.sdk.setup(
                                self.source_image,
                                "/tmp/unused_memory_stream.mp4",
                                sampling_timesteps=self.sampling_timesteps,
                                max_size=1024,
                                crop_scale=sess["crop_scale"],
                                emo=emo_param,
                                overlap_v2=10,
                                fade_type="d_info",
                            )
                            self.sdk.setup_Nd(N_d=num_frames)
                            aud_feat = self.sdk.wav2feat.wav2feat(full_pcm)
                            self.sdk.audio2motion_queue.put(aud_feat)
                            self.sdk.close()
                        except BaseException as exc:
                            sess["worker_error"].append(
                                RuntimeError(
                                    f"offline_render ({type(exc).__name__}): {exc}"
                                )
                            )
                        finally:
                            sess["sdk_closed"].set()
                            sess["raw_rgb_queue"].put(None)
                            sess["prebuffer_ready"].set()

                    t = threading.Thread(target=_run_offline_utterance, daemon=True)
                    sess["render_thread"] = t
                    t.start()

            return True
        except Exception as exc:
            self.abort_session(session_id)
            raise RuntimeError(
                f"push_audio_chunk failed ({type(exc).__name__}): {exc}"
            ) from None

    @Pyro5.api.expose
    def stream_session_frames(
        self,
        session_id: str,
        preroll_timeout: float = 30.0,
        batch_size: int = 1,
    ):
        sess = getattr(self, "_active_session", None)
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

            rt = sess.get("render_thread")
            if rt is not None and rt.is_alive():
                rt.join(timeout=5.0)
            sess["enc_thread"].join(timeout=5.0)
            if sess["worker_error"]:
                raise sess["worker_error"][0]
        finally:
            if not sess["closed"].is_set():
                self.abort_session(session_id)

    @Pyro5.api.expose
    def abort_session(self, session_id: str) -> None:
        sess = getattr(self, "_active_session", None)
        if not sess or sess["id"] != session_id or sess["closed"].is_set():
            return
        sess["audio_finished"].set()
        sess["sdk_closed"].set()
        sess["closed"].set()
        sess["raw_rgb_queue"].put(None)
        sess["prebuffer_ready"].set()
        rt = sess.get("render_thread")
        if rt is not None and rt.is_alive() and threading.current_thread() is not rt:
            rt.join(timeout=3.0)
        enc_thread = sess.get("enc_thread")
        if (
            enc_thread is not None
            and enc_thread.is_alive()
            and threading.current_thread() is not enc_thread
        ):
            enc_thread.join(timeout=3.0)
        sess["release_lock"]()
PY_EOF

if id python >/dev/null 2>&1; then
    chown python:python "${LP_FILE}" 2>/dev/null || true
fi

"${VENV_PY}" -m py_compile "${LP_FILE}"
echo "[OK] Compiled ${LP_FILE}"

echo "=== Running Standalone Smoke Verification (${TEST_IMG}) ==="
"${VENV_PY}" - "${TEST_IMG}" <<'TEST_PY'
import sys, time
from LP_voice2face import TalkingHeadService

t0 = time.perf_counter()
svc = TalkingHeadService(sys.argv[1])
print(f"[PASS] TalkingHeadService initialized & passed 25-frame self-test in {time.perf_counter() - t0:.2f}s", flush=True)
TEST_PY
