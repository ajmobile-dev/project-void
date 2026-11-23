#!/usr/bin/env python3
"""
Unified Talking Head Pyro5 Server (voice2face.py)
Supports NVIDIA Blackwell (g7e.2xlarge), Ada Lovelace (g6e.xlarge / L40S),
Apple Silicon (MPS), and CPU fallback with zero-disk in-memory streaming.
"""
import sys
import types

# 1. Bypass headless PortAudio/sounddevice crashes on cloud/headless nodes
sys.modules["sounddevice"] = types.ModuleType("sounddevice")

import os
import io
import queue
import threading
import argparse
import cv2
import numpy as np
import soundfile as sf
import librosa
import torch
import Pyro5.api
import Pyro5

# 2. Enable TensorFloat-32 (TF32) and CuDNN benchmark for Blackwell (g7e) & Ada (g6e)
if torch.cuda.is_available():
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    torch.backends.cudnn.benchmark = True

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
    def __init__(self, source_image_path: str, steps_override: int = None):
        self.cfg_pkl = os.path.join(DITTO_ROOT, "checkpoints/ditto_cfg/v0.4_hubert_cfg_pytorch.pkl")
        self.data_root = os.path.join(DITTO_ROOT, "checkpoints/ditto_pytorch")
        self.source_image = os.path.abspath(source_image_path)

        if not os.path.isfile(self.source_image):
            raise FileNotFoundError(f"Source image not found at: {self.source_image}")

        # Auto-detect hardware tier and set optimal diffusion steps
        if torch.cuda.is_available():
            vram_gb = torch.cuda.get_device_properties(0).total_memory / 1e9
            gpu_name = torch.cuda.get_device_name(0)
            # g7e (RTX PRO 6000 Blackwell ~102GB) -> 25 steps | g6e (L40S ~48GB) -> 10 steps
            self.sampling_timesteps = steps_override if steps_override else (25 if vram_gb > 80 else 10)
            print(f"[CUDA] Detected {gpu_name} ({vram_gb:.1f} GB VRAM) -> Using {self.sampling_timesteps} diffusion steps.")
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            torch.set_default_device("mps")
            self.sampling_timesteps = steps_override if steps_override else 10
            print(f"[MPS] Detected Apple Silicon -> Using {self.sampling_timesteps} diffusion steps.")
        else:
            torch.set_default_device("cpu")
            self.sampling_timesteps = steps_override if steps_override else 10
            print(f"[CPU] Fallback active -> Using {self.sampling_timesteps} diffusion steps.")

        print(f"Loading Ditto PyTorch models using avatar: {self.source_image} ...")
        self.sdk = StreamSDK(self.cfg_pkl, self.data_root)

        # Fallback if MediaPipe Landmark478 misses stylized/wireframe faces
        orig_get_eye_info = self.sdk.avatar_registrar.source2info._get_eye_info

        def safe_get_eye_info(img_crop):
            try:
                return orig_get_eye_info(img_crop)
            except IndexError:
                eye_open = np.array([[0.35, 0.35]], dtype=np.float32)
                eye_ball = np.zeros((1, 6), dtype=np.float32)
                return eye_open, eye_ball

        self.sdk.avatar_registrar.source2info._get_eye_info = safe_get_eye_info
        self.lock = threading.Lock()
        print("TalkingHead Engine Ready.")

    def convert2face(self, audio_data: bytes):
        """
        Pyro5 generator: accepts TTS audio bytes in memory and yields
        (jpeg_frame_bytes, audio_pcm_slice_bytes, frame_index) at 25 FPS.
        """
        with self.lock:
            # 1. Decode incoming WAV/PCM bytes in memory to 16kHz float32 mono
            audio_buf = io.BytesIO(audio_data)
            speech_16k, sr = sf.read(audio_buf, dtype="float32")
            if speech_16k.ndim > 1:
                speech_16k = speech_16k.mean(axis=1)
            if sr != 16000:
                speech_16k = librosa.resample(speech_16k, orig_sr=sr, target_sr=16000)

            # 2. Hijack VideoWriterByImageIO BEFORE setup() runs so imageio never touches disk
            frame_out_queue = queue.Queue()
            stream_pipeline_offline.VideoWriterByImageIO = lambda *a, **kw: InMemoryCollector(frame_out_queue)

            # Register avatar with hardware-scaled diffusion steps
            self.sdk.setup(
                self.source_image,
                "/tmp/unused_memory_stream.mp4",
                sampling_timesteps=self.sampling_timesteps,
                max_size=1024,
            )

            # Calculate frame count at 25 FPS (640 samples per frame @ 16kHz)
            samples_per_frame = 640
            num_frames = int(np.ceil(len(speech_16k) / samples_per_frame))
            self.sdk.setup_Nd(N_d=num_frames)

            # 3. Feed extracted HuBERT features into the pipeline in a background thread
            worker_error = []

            def feed_audio():
                try:
                    aud_feat = self.sdk.wav2feat.wav2feat(speech_16k)
                    self.sdk.audio2motion_queue.put(aud_feat)
                    self.sdk.close()
                except Exception as e:
                    worker_error.append(e)
                finally:
                    frame_out_queue.put(None)

            feeder = threading.Thread(target=feed_audio, daemon=True)
            feeder.start()

            # 4. Stream frames out with a timeout check
            frame_idx = 0
            while True:
                try:
                    frame_rgb = frame_out_queue.get(timeout=0.5)
                except queue.Empty:
                    if getattr(self.sdk, "worker_exception", None) is not None:
                        raise self.sdk.worker_exception
                    if worker_error:
                        raise worker_error[0]
                    if getattr(self.sdk, "stop_event", None) and self.sdk.stop_event.is_set() and not feeder.is_alive():
                        break
                    continue

                if frame_rgb is None:
                    break

                frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
                _, jpeg_buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])

                aud_start = frame_idx * samples_per_frame
                aud_slice = speech_16k[aud_start : aud_start + samples_per_frame].tobytes()

                yield (jpeg_buf.tobytes(), aud_slice, frame_idx)
                frame_idx += 1

            feeder.join()
            if getattr(self.sdk, "worker_exception", None) is not None:
                raise self.sdk.worker_exception
            if worker_error:
                raise worker_error[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Unified TalkingHead Pyro5 Server (g7e / g6e / MPS)")
    parser.add_argument("source_image", help="Path to the avatar face image (.png/.jpg)")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=9090, help="Bind port (default: 9090)")
    parser.add_argument("--steps", type=int, default=None, help="Optional override for sampling_timesteps")
    args = parser.parse_args()

    service_instance = TalkingHeadService(args.source_image, steps_override=args.steps)

    daemon = Pyro5.api.Daemon(host=args.host, port=args.port)
    uri = daemon.register(service_instance, objectId="talking_head_service")
    print(f"Talking Head Service warm and listening on: {uri}")
    daemon.requestLoop()