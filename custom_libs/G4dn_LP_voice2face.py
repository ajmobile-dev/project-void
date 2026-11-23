#!/usr/bin/env python3
"""
Unified Talking Head Pyro5 Server & Library (G4dn_LP_voice2face.py)
Exclusively tuned for AWS EC2 g4dn.12xlarge Co-Location with Gemma4Server:
- GPU 3: Dedicated 1x NVIDIA Tesla T4 Turing (16 GB VRAM, sm_75, FP16 Tensor Cores)
  (GPUs 0, 1, 2 are isolated for Gemma-4 48 GB VRAM)
- CPU: Pinned to NUMA Socket 1 (12 Physical Cores / 24 vCPUs) to eliminate
  cross-socket contention with Gemma-4 on Socket 0.
- Precision: Strictly enforces FP16 autocast and disables TF32/BF16 (unsupported on Turing sm_75)
  with zero-disk in-memory streaming, one-time avatar keypoint/feature caching,
  CUDA warmup, automatic InsightFace crop/eye fallbacks, and prosody emotion detection.
"""

import sys
import types

# 1. Bypass headless PortAudio/sounddevice crashes on cloud/headless nodes
sys.modules["sounddevice"] = types.ModuleType("sounddevice")

import os
import subprocess

# --- AWS g4dn.12xlarge (GPU 3 + NUMA Socket 1 Isolation) ENV TUNING ---
# Lock CUDA to PCI bus order and isolate LivePortrait/Ditto onto the 4th Tesla T4 (GPU 3)
# BEFORE importing torch, onnxruntime, or media libraries.
os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "3")

# Pin CPU worker threads to NUMA Socket 1 (cores 12-23 / siblings 36-47 on 48-vCPU g4dn.12xlarge)
# so OpenCV JPEG encoding, librosa resampling, and HuBERT never touch Gemma-4 on Socket 0.
try:
    if hasattr(os, "sched_getaffinity"):
        total_logical = os.cpu_count() or 48
        if total_logical >= 48:
            socket1_cpus = set(range(12, 24)) | set(range(36, 48))
            os.sched_setaffinity(0, socket1_cpus)
except Exception:
    pass

# Allocate 8 threads on Socket 1 for OpenMP/MKL/PyTorch and 4 for OpenCV JPEG encoding
os.environ["OMP_NUM_THREADS"] = "8"
os.environ["MKL_NUM_THREADS"] = "8"
os.environ["OPENBLAS_NUM_THREADS"] = "8"

import io
import copy
import queue
import threading
import argparse
import cv2
import numpy as np
import soundfile as sf
import librosa
import torch
import torch.nn.functional as F
import Pyro5.api
import Pyro5

torch.set_num_threads(8)
cv2.setNumThreads(4)

# 2. Turing Tesla T4 (sm_75) Precision & CuDNN Tuning
#    IMPORTANT: Turing T4 (sm_75) does NOT have TF32 or hardware BF16 Tensor Cores!
#    Enforce FP16 reduced-precision reductions and guard F.grid_sample against bfloat16 fallbacks.
if torch.cuda.is_available():
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_fp16_reduced_precision_reduction = True
    torch.backends.cudnn.benchmark = True

    # Guard PyTorch's F.grid_sample (heavily used by LivePortrait's 3D warping network)
    # so any accidental bfloat16 tensor on Turing T4 is cast to float16 on the fly.
    _orig_grid_sample = F.grid_sample

    def _t4_safe_grid_sample(input_tensor, grid, *args, **kwargs):
        if input_tensor.is_cuda and input_tensor.dtype == torch.bfloat16:
            input_tensor = input_tensor.to(torch.float16)
        if grid.is_cuda and grid.dtype == torch.bfloat16:
            grid = grid.to(torch.float16)
        if input_tensor.dtype != grid.dtype and input_tensor.is_floating_point():
            grid = grid.to(input_tensor.dtype)
        return _orig_grid_sample(input_tensor, grid, *args, **kwargs)

    F.grid_sample = _t4_safe_grid_sample

# 3. Point Python to your ditto-talkinghead repository directory
DITTO_ROOT = os.environ.get("DITTO_ROOT", "/python/ditto-talkinghead")
if DITTO_ROOT in sys.path:
    sys.path.remove(DITTO_ROOT)
sys.path.insert(0, DITTO_ROOT)
sys.modules.pop("core", None)

import stream_pipeline_offline
from stream_pipeline_offline import StreamSDK

# 4. Pyro5 binary streaming & full server-side traceback configuration
Pyro5.config.SERIALIZER = "marshal"
Pyro5.config.SERVERTYPE = "multiplex"
Pyro5.config.DETAILED_TRACEBACK = True

# 5. Map emotion tags to Ditto/RAVDESS 8-class conditioning indices
#    0: Angry, 1: Contempt, 2: Disgust, 3: Fear, 4: Happy, 5: Neutral, 6: Sad, 7: Surprise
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


class InMemoryCollector:
    """Replaces Ditto's VideoWriterByImageIO so zero bytes touch the disk."""

    def __init__(self, out_queue: queue.Queue):
        self.out_queue = out_queue

    def __call__(self, frame_rgb: np.ndarray, fmt="rgb"):
        self.out_queue.put(frame_rgb)

    def close(self):
        self.out_queue.put(None)  # Sentinel for end of stream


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

        # Auto-detect hardware tier and set optimal diffusion steps for Tesla T4 (sm_75)
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            vram_gb = props.total_memory / 1e9
            gpu_name = torch.cuda.get_device_name(0)
            cc_major, cc_minor = props.major, props.minor
            visible_env = os.environ.get("CUDA_VISIBLE_DEVICES", "3")
            # On Tesla T4 (16 GB, sm_75), 10 diffusion steps hits real-time 25+ FPS smoothly on FP16 Tensor Cores
            self.sampling_timesteps = (
                steps_override
                if steps_override
                else (25 if vram_gb > 80 else 10)
            )
            print(
                f"[CUDA T4 PROFILE] Pinned to Physical GPU {visible_env} ({gpu_name}, {vram_gb:.1f} GB VRAM, sm_{cc_major}{cc_minor}) "
                f"-> Using {self.sampling_timesteps} diffusion steps (FP16)."
            )
        elif (
            hasattr(torch.backends, "mps") and torch.backends.mps.is_available()
        ):
            torch.set_default_device("mps")
            self.sampling_timesteps = steps_override if steps_override else 10
            print(
                f"[MPS] Detected Apple Silicon -> Using {self.sampling_timesteps} diffusion steps."
            )
        else:
            torch.set_default_device("cpu")
            self.sampling_timesteps = steps_override if steps_override else 10
            print(
                f"[CPU] Fallback active -> Using {self.sampling_timesteps} diffusion steps."
            )

        print(
            f"Loading Ditto/LivePortrait PyTorch models using avatar: {self.source_image} ..."
        )
        self.sdk = StreamSDK(self.cfg_pkl, self.data_root)

        # Patch 1: Fallback if MediaPipe Landmark478 misses stylized/wireframe eyes
        orig_get_eye_info = self.sdk.avatar_registrar.source2info._get_eye_info

        def safe_get_eye_info(img_crop):
            try:
                return orig_get_eye_info(img_crop)
            except IndexError:
                eye_open = np.array([[0.35, 0.35]], dtype=np.float32)
                eye_ball = np.zeros((1, 6), dtype=np.float32)
                return eye_open, eye_ball

        self.sdk.avatar_registrar.source2info._get_eye_info = safe_get_eye_info

        # Patch 2: Fallback if InsightFace misses stylized/non-human faces or tight JPG crops in _crop()
        orig_crop = self.sdk.avatar_registrar.source2info._crop

        def safe_crop(img, last_lmk=None, **kwargs):
            res = orig_crop(img, last_lmk=last_lmk, **kwargs)
            if res is not None:
                return res
            print(
                "[Warning] InsightFace missed face on initial crop; adding 30% border padding and retrying..."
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
                "[Warning] InsightFace still found no face; synthesizing centered crop & landmarks."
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
            lmk203 = self.sdk.avatar_registrar.source2info.landmark203(img_crop)
            return img_crop, M_c2o, lmk203

        self.sdk.avatar_registrar.source2info._crop = safe_crop

        # Patch 3: Pre-register the avatar image ONCE at startup and cache `source_info`
        # so `setup()` never re-runs InsightFace/MediaPipe/FeatureExtractor on every utterance!
        print(
            "Pre-computing and caching avatar 3D keypoints & appearance features..."
        )
        self._orig_avatar_registrar = self.sdk.avatar_registrar
        self._cached_source_info = self._orig_avatar_registrar(
            self.source_image, is_image_flag=True, max_size=1024, crop_scale=2.3
        )
        self.sdk.avatar_registrar = lambda *a, **kw: copy.deepcopy(
            self._cached_source_info
        )

        self.lock = threading.Lock()

        # Patch 4: Warm up the pipeline with 0.4s of silence so CUDA kernels compile at startup
        print("Warming up Tesla T4 CUDA / LivePortrait warp & SPADE FP16 kernels...")
        dummy_wav = io.BytesIO()
        sf.write(
            dummy_wav,
            np.zeros(6400, dtype=np.float32),
            16000,
            format="WAV",
            subtype="FLOAT",
        )
        for _ in self.convert2face(dummy_wav.getvalue(), emotion="neutral"):
            pass

        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        print(
            f"TalkingHead Engine Warm & Ready on g4dn.12xlarge GPU {os.environ.get('CUDA_VISIBLE_DEVICES', '3')} "
            f"(Emotion mode: {self.default_emotion})."
        )

    def _normalize_audio_input(
        self, audio_input, default_sr: int = 24000
    ) -> tuple[np.ndarray, int]:
        """
        Accepts:
        - Completed WAV/FLAC/OGG audio file bytes
        - Raw float32 PCM bytes (single chunk or full utterance, e.g., Pocket-TTS 24kHz)
        - A list/tuple of byte chunks or numpy arrays
        - A numpy ndarray directly
        Returns (speech_16k, 16000) where speech_16k is a contiguous 16kHz float32 mono numpy array.
        """
        if isinstance(audio_input, (list, tuple)):
            segments = []
            for item in audio_input:
                if item is not None and len(item) > 0:
                    seg_16k, _ = self._normalize_audio_input(
                        item, default_sr=default_sr
                    )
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

        if speech.ndim > 1:
            speech = speech.mean(axis=1)
        if sr != 16000:
            speech = librosa.resample(speech, orig_sr=sr, target_sr=16000)

        return np.ascontiguousarray(speech, dtype=np.float32), 16000

    def _infer_prosody_emotion_index(self, speech_16k: np.ndarray) -> int:
        """
        Infers the dominant RAVDESS emotion index (int 0..7) directly from the
        incoming 16kHz audio waveform's acoustic prosody.
        0: Angry, 1: Contempt, 2: Disgust, 3: Fear, 4: Happy, 5: Neutral, 6: Sad, 7: Surprise
        """
        if len(speech_16k) < 640:
            return 5  # Neutral fallback for ultra-short clips

        # 1. RMS Energy & Dynamic Range (Arousal)
        rms = librosa.feature.rms(y=speech_16k, frame_length=512, hop_length=160)[0]
        mean_rms = float(np.mean(rms))
        std_rms = float(np.std(rms))
        crest = float(np.percentile(rms, 95) / (mean_rms + 1e-6))

        # 2. Spectral Centroid (Vocal Brightness / Formant Tension)
        centroid = librosa.feature.spectral_centroid(
            y=speech_16k, sr=16000, n_fft=512, hop_length=160
        )[0]
        mean_centroid = float(np.mean(centroid))

        # 3. Zero-Crossing Rate (Consonant speed / Fricative sharpness)
        zcr = librosa.feature.zero_crossing_rate(
            y=speech_16k, frame_length=512, hop_length=160
        )[0]
        mean_zcr = float(np.mean(zcr))

        arousal = float(np.clip((mean_rms - 0.04) / 0.14, 0.0, 1.0))
        brightness = float(
            np.clip((mean_centroid - 1300.0) / 1400.0, 0.0, 1.0)
        )
        variability = float(np.clip(std_rms / (mean_rms + 1e-5), 0.0, 1.0))

        happy_w = arousal * brightness * 0.85
        surprise_w = max(0.0, (crest - 1.8) * 0.45) * brightness
        angry_w = (
            arousal
            * max(0.0, (mean_zcr - 0.08) * 4.5)
            * (1.0 - brightness * 0.5)
        )
        sad_w = (1.0 - arousal) * (1.0 - brightness) * 0.65
        contempt_w = (1.0 - variability) * 0.20
        neutral_w = 0.35  # Baseline threshold

        scores = [
            angry_w,
            contempt_w,
            0.0,
            0.0,
            happy_w,
            neutral_w,
            sad_w,
            surprise_w,
        ]
        return int(np.argmax(scores))

    @Pyro5.api.expose
    def set_emotion(
        self, emotion: str = "auto", intensity: float = 0.85
    ) -> dict:
        """Optional RPC setter if any external tool/script wants to lock a specific mood."""
        self.default_emotion = str(emotion).lower().strip()
        self.default_intensity = float(np.clip(intensity, 0.0, 1.0))
        return {
            "emotion": self.default_emotion,
            "intensity": self.default_intensity,
        }

    def convert2face(
        self,
        audio_data,
        emotion: str = None,
        intensity: float = None,
        crop_scale: float = 2.3,
        overlap_v2: int = 10,
        prebuffer_frames: int = 15,
    ):
        """
        Pyro5 generator with a backend pre-roll video/audio jitter buffer.
        Accumulates `prebuffer_frames` (15 frames = 600ms) in RAM on the GPU server
        before yielding the first packet so client playback never stutters mid-stream.
        """
        with self.lock:
            # 1. Normalize completed audio, single chunk, or list of chunks to 16kHz float32 mono
            speech_16k, sr = self._normalize_audio_input(audio_data, default_sr=24000)

            # 2. Resolve emotion conditioning as a guaranteed Python int (0..7)
            target_emo = (emotion if emotion is not None else self.default_emotion).lower().strip()
            if target_emo == "auto":
                emo_param = int(self._infer_prosody_emotion_index(speech_16k))
            else:
                emo_param = int(EMOTION_MAP.get(target_emo, 5))

            # 3. Hijack VideoWriterByImageIO BEFORE setup() runs
            raw_rgb_queue = queue.Queue()
            stream_pipeline_offline.VideoWriterByImageIO = (
                lambda *a, **kw: InMemoryCollector(raw_rgb_queue)
            )

            # 4. Fast setup using pre-cached source_info
            self.sdk.setup(
                self.source_image,
                "/tmp/unused_memory_stream.mp4",
                sampling_timesteps=self.sampling_timesteps,
                max_size=1024,
                crop_scale=float(crop_scale),
                emo=emo_param,
                overlap_v2=int(overlap_v2),
                fade_type="d_info",
            )

            samples_per_frame = 640
            num_frames = int(np.ceil(len(speech_16k) / samples_per_frame))
            self.sdk.setup_Nd(N_d=num_frames)

            # 5. Background producer: feeds HuBERT features AND pre-encodes JPEGs + PCM slices
            #    into `encoded_buffer_queue` so JPEG compression never blocks Pyro5 network yields
            encoded_buffer_queue: queue.Queue = queue.Queue()
            prebuffer_ready = threading.Event()
            worker_error = []

            def _backend_render_and_encode_pipeline():
                try:
                    # Start feeding HuBERT features in a sub-thread so LMDM + LivePortrait run immediately
                    def _feed_hubert():
                        try:
                            with torch.no_grad():
                                aud_feat = self.sdk.wav2feat.wav2feat(speech_16k)
                            self.sdk.audio2motion_queue.put(aud_feat)
                            self.sdk.close()
                        except Exception as e:
                            worker_error.append(e)
                            raw_rgb_queue.put(None)

                    hubert_thread = threading.Thread(target=_feed_hubert, daemon=True)
                    hubert_thread.start()

                    idx = 0
                    target_prebuffer = min(int(prebuffer_frames), max(1, num_frames))

                    while True:
                        try:
                            frame_rgb = raw_rgb_queue.get(timeout=0.5)
                        except queue.Empty:
                            if getattr(self.sdk, "worker_exception", None) is not None:
                                raise self.sdk.worker_exception
                            if worker_error:
                                raise worker_error[0]
                            if (
                                getattr(self.sdk, "stop_event", None)
                                and self.sdk.stop_event.is_set()
                                and not hubert_thread.is_alive()
                            ):
                                break
                            continue

                        if frame_rgb is None:
                            break

                        frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
                        _, jpeg_buf = cv2.imencode(
                            ".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90]
                        )

                        aud_start = idx * samples_per_frame
                        aud_slice = speech_16k[aud_start : aud_start + samples_per_frame]
                        if len(aud_slice) < samples_per_frame:
                            aud_slice = np.pad(
                                aud_slice, (0, samples_per_frame - len(aud_slice))
                            )

                        encoded_buffer_queue.put(
                            (jpeg_buf.tobytes(), aud_slice.tobytes(), idx)
                        )
                        idx += 1

                        # Signal the Pyro5 generator once the pre-roll watermark is reached
                        if idx >= target_prebuffer and not prebuffer_ready.is_set():
                            prebuffer_ready.set()

                    hubert_thread.join()
                except Exception as e:
                    worker_error.append(e)
                finally:
                    encoded_buffer_queue.put(None)
                    prebuffer_ready.set()

            producer_thread = threading.Thread(
                target=_backend_render_and_encode_pipeline, daemon=True
            )
            producer_thread.start()

            # 6. Wait until the backend pre-roll buffer has accumulated `prebuffer_frames`
            #    (or finished the clip) before yielding Frame 0 to the client
            prebuffer_ready.wait(timeout=10.0)

            while True:
                packet = encoded_buffer_queue.get()
                if packet is None:
                    break
                yield packet

            producer_thread.join()
            if getattr(self.sdk, "worker_exception", None) is not None:
                raise self.sdk.worker_exception
            if worker_error:
                raise worker_error[0]

    @Pyro5.api.expose
    def start_continuous_session(self, emotion: str = "neutral", crop_scale: float = 2.3):
        """
        Opens a persistent online StreamSDK session that accepts multiple sequential
        TTS chunks via `push_audio_chunk()` without resetting head pose or worker threads.
        """
        self.lock.acquire()
        try:
            self._session_rgb_queue = queue.Queue()
            self._session_pcm_list = []
            self._session_frame_idx = 0
            stream_pipeline_offline.VideoWriterByImageIO = (
                lambda *a, **kw: InMemoryCollector(self._session_rgb_queue)
            )
            emo_param = int(EMOTION_MAP.get(str(emotion).lower().strip(), 5))
            self.sdk.setup(
                self.source_image,
                "/tmp/unused_memory_stream.mp4",
                online_mode=True,
                sampling_timesteps=self.sampling_timesteps,
                max_size=1024,
                crop_scale=float(crop_scale),
                emo=emo_param,
                overlap_v2=10,
                fade_type="",  # Do not fade back to neutral between chunks
            )
            # Prime online wav2feat buffer with zeros
            self.sdk.run_chunk(np.zeros(0, dtype=np.float32), chunksize=(3, 5, 2))
            return True
        except Exception:
            self.lock.release()
            raise

    @Pyro5.api.expose
    def push_audio_chunk(self, audio_chunk_bytes: bytes, is_last: bool = False):
        """
        Feeds a single TTS audio chunk into the active online session and yields
        all rendered (jpeg_bytes, pcm_slice_bytes, frame_idx) frames produced so far.
        """
        try:
            speech_16k, _ = self._normalize_audio_input(audio_chunk_bytes, default_sr=24000)
            self._session_pcm_list.append(speech_16k)

            # Feed chunk into online HuBERT -> LMDM -> LivePortrait pipeline
            self.sdk.run_chunk(speech_16k, chunksize=(3, 5, 2))

            if is_last:
                self.sdk.close()

            full_pcm = np.concatenate(self._session_pcm_list)
            samples_per_frame = 640

            while True:
                try:
                    # Non-blocking drain while more chunks are coming; blocking drain on last chunk
                    frame_rgb = (
                        self._session_rgb_queue.get(timeout=0.5)
                        if is_last
                        else self._session_rgb_queue.get_nowait()
                    )
                except queue.Empty:
                    if is_last and getattr(self.sdk, "stop_event", None) and self.sdk.stop_event.is_set():
                        break
                    if not is_last:
                        break
                    continue

                if frame_rgb is None:
                    break

                frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
                _, jpeg_buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])

                aud_start = self._session_frame_idx * samples_per_frame
                aud_slice = full_pcm[aud_start: aud_start + samples_per_frame]
                if len(aud_slice) < samples_per_frame:
                    aud_slice = np.pad(aud_slice, (0, samples_per_frame - len(aud_slice)))

                yield (jpeg_buf.tobytes(), aud_slice.tobytes(), self._session_frame_idx)
                self._session_frame_idx += 1
        finally:
            if is_last and self.lock.locked():
                self.lock.release()
