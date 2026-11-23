#!/usr/bin/env python3
"""Webcam & Microphone Streamers for Project DELORES.

Provides:
- stream(): Yields raw JPEG bytes for UI/display.
- mp4stream(): Captures synchronized 16kHz Mono audio + H.264 video into in-memory MP4 bytes for Gemma 4 12B.
"""

from dataclasses import dataclass
import io
import logging
import threading
import time
from typing import Generator, Optional
import av
import cv2
import numpy as np
import sounddevice as sd

# Configure structured logging for production observability
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("CameraStreamer")


@dataclass(frozen=True)
class CameraConfig:
    """Configuration profile optimized for Logitech C922 and BRIO hardware capabilities."""

    device_index: int
    width: int = 432  # 16:9 macroblock-compliant width
    height: int = 240  # 16:9 macroblock-compliant height
    fps: int = 30  # Standard capture frame rate
    jpeg_quality: int = 80  # Compression trade-off balance for streaming bytes


class ProductionCameraStreamer:
    """Thread-safe camera controller that handles frame ingestion in a background thread

    to decouple hardware I/O constraints from the streaming consumption rate.
    """

    def __init__(self, config: CameraConfig):
        self.config = config
        self._cap: Optional[cv2.VideoCapture] = None
        self._running = False
        self._lock = threading.Lock()
        self._latest_frame: Optional[bytes] = None
        self._latest_raw_frame: Optional[np.ndarray] = None
        self._worker_thread: Optional[threading.Thread] = None

    def _initialize_hardware(self) -> None:
        """Configures the OS-level video capture API backend."""
        backend = cv2.CAP_ANY
        self._cap = cv2.VideoCapture(self.config.device_index, backend)

        if not self._cap.isOpened():
            raise RuntimeError(
                f"Failed to open camera at index {self.config.device_index}"
            )

        # Request MJPEG encoding from the hardware level for high throughput on USB buses
        self._cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.width)
        self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.height)
        self._cap.set(cv2.CAP_PROP_FPS, self.config.fps)

        logger.info(
            f"Hardware initialized successfully. Resolution:"
            f" {self.config.width}x{self.config.height} @ {self.config.fps}FPS"
        )

    def start(self) -> None:
        """Starts the background frame capture loop."""
        with self._lock:
            if self._running:
                return
            self._initialize_hardware()
            self._running = True
            self._worker_thread = threading.Thread(
                target=self._capture_loop, daemon=True
            )
            self._worker_thread.start()
            logger.info("Background capture thread dispatched.")

    def _capture_loop(self) -> None:
        """Continuous frame ingestion loop tracking hardware health."""
        encode_param = [
            int(cv2.IMWRITE_JPEG_QUALITY),
            self.config.jpeg_quality,
        ]

        while self._running:
            ret, frame = self._cap.read()
            if not ret:
                logger.warning(
                    "Blank frame grabbed or hardware disconnected. Attempting"
                    " to recover..."
                )
                time.sleep(0.5)
                continue

            # Encode frame to JPEG memory buffer for UI streaming
            success, buffer = cv2.imencode(".jpg", frame, encode_param)
            if success:
                frame_bytes = buffer.tobytes()
                with self._lock:
                    self._latest_frame = frame_bytes
                    self._latest_raw_frame = frame

            # Prevent CPU thrashing if hardware returns faster than requested FPS
            time.sleep(1 / self.config.fps)

    def get_frame(self) -> Optional[bytes]:
        """Thread-safe access to the latest encoded JPEG byte frame."""
        with self._lock:
            return self._latest_frame

    def get_raw_frame(self) -> Optional[np.ndarray]:
        """Thread-safe access to the latest uncompressed BGR numpy frame matrix."""
        with self._lock:
            return (
                self._latest_raw_frame.copy()
                if self._latest_raw_frame is not None
                else None
            )

    def stop(self) -> None:
        """Gracefully tears down background threads and releases OS hardware hooks."""
        with self._lock:
            self._running = False

        if self._worker_thread:
            self._worker_thread.join(timeout=2.0)

        with self._lock:
            if self._cap and self._cap.isOpened():
                self._cap.release()
            self._latest_frame = None
            self._latest_raw_frame = None
            logger.info("Camera resources released cleanly.")

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()


# -----------------------------------------------------------------------------
# Standard UI Image Streamer
# -----------------------------------------------------------------------------
def stream(device_index: int = 0) -> Generator[bytes, None, None]:
    """Production-grade generator function yielding raw JPEG bytes.

    Automatically handles setup, thread pacing, and cleanup via context
    tracking.
    """
    config = CameraConfig(device_index=device_index)

    with ProductionCameraStreamer(config) as streamer:
        logger.info(
            f"Stream generation started for camera index {device_index}"
        )
        last_yield_time = 0.0
        frame_interval = 1.0 / config.fps

        while True:
            current_time = time.time()
            if current_time - last_yield_time >= frame_interval:
                frame = streamer.get_frame()
                if frame is not None:
                    yield frame
                    last_yield_time = current_time
                else:
                    time.sleep(0.01)
            else:
                time.sleep(0.001)


# -----------------------------------------------------------------------------
# Gemma 4 12B Unified Audio/Video MP4 Generator
# -----------------------------------------------------------------------------
def _mux_av_to_mp4(
    video_frames: list[np.ndarray],
    audio_samples: np.ndarray,
    video_fps: int = 30,
    audio_sample_rate: int = 16000,
) -> bytes:
    """Muxes uncompressed BGR video frames and 16kHz mono audio into an in-memory MP4

    container matching Gemma 4 12B ingestion specifications.
    Uses direct PyAV C-API bindings (strictly zero subprocess).
    """
    output_buffer = io.BytesIO()
    container = av.open(output_buffer, mode="w", format="mp4")

    # 1. Setup H.264 Video Stream
    v_stream = container.add_stream("h264", rate=video_fps)
    h, w = video_frames[0].shape[:2]
    v_stream.width = w
    v_stream.height = h
    v_stream.pix_fmt = "yuv420p"
    # Fast real-time profile for low latency
    v_stream.options = {"preset": "ultrafast", "tune": "zerolatency"}

    # 2. Setup AAC Audio Stream (16 kHz Mono Float32)
    a_stream = container.add_stream("aac", rate=audio_sample_rate)
    a_stream.layout = "mono"
    a_stream.format = "fltp"

    # 3. Encode Video Frames
    for idx, bgr_img in enumerate(video_frames):
        rgb_img = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2RGB)
        v_frame = av.VideoFrame.from_ndarray(rgb_img, format="rgb24")
        v_frame.pts = idx
        for packet in v_stream.encode(v_frame):
            container.mux(packet)

    for packet in v_stream.encode():
        container.mux(packet)

    # 4. Encode Audio Samples in 1024-sample AAC frames
    audio_flat = audio_samples.flatten()
    chunk_size = 1024
    audio_pts = 0

    for i in range(0, len(audio_flat), chunk_size):
        chunk = audio_flat[i : i + chunk_size]
        if len(chunk) < chunk_size:
            padded = np.zeros(chunk_size, dtype=np.float32)
            padded[: len(chunk)] = chunk
            chunk = padded

        frame_data = chunk.reshape(1, -1)
        a_frame = av.AudioFrame.from_ndarray(
            frame_data, format="flt", layout="mono"
        )
        a_frame.sample_rate = audio_sample_rate
        a_frame.pts = audio_pts
        audio_pts += chunk_size

        for packet in a_stream.encode(a_frame):
            container.mux(packet)

    for packet in a_stream.encode():
        container.mux(packet)

    container.close()
    return output_buffer.getvalue()


def mp4stream(
    device_index: int = 0, duration: float = 5.0
) -> Generator[bytes, None, None]:
    """Captures synchronized audio (16kHz Mono) and video from the camera hardware

    and yields complete, in-memory MP4 byte blocks of length `duration`.

    Adheres strictly to Google DeepMind's Gemma 4 12B unified multimodal input specs:
    - Audio: 16 kHz, 1-channel Mono, Float32 scaled [-1.0, 1.0].
    - Video: H.264 MP4, 432x240 @ 30 FPS.
    - Yields: raw `bytes` representing a complete, self-contained .mp4 file.
    """
    config = CameraConfig(device_index=device_index)
    audio_sr = 16000
    total_audio_samples = int(duration * audio_sr)

    with ProductionCameraStreamer(config) as streamer:
        logger.info(
            f"Gemma MP4 A/V stream active: Dev {device_index} | Duration:"
            f" {duration}s | Audio: 16kHz Mono"
        )

        # Allow camera warmup
        time.sleep(0.2)

        while True:
            # 1. Dispatch non-blocking hardware audio recording (16kHz mono float32)
            audio_buffer = sd.rec(
                total_audio_samples,
                samplerate=audio_sr,
                channels=1,
                dtype="float32",
            )

            # 2. Concurrently accumulate video frames over the duration window
            video_frames: list[np.ndarray] = []
            start_time = time.time()
            frame_interval = 1.0 / config.fps
            last_frame_time = 0.0

            while (time.time() - start_time) < duration:
                now = time.time()
                if now - last_frame_time >= frame_interval:
                    raw_frame = streamer.get_raw_frame()
                    if raw_frame is not None:
                        video_frames.append(raw_frame)
                        last_frame_time = now
                time.sleep(0.001)

            # 3. Wait for audio stream hardware buffer to complete
            sd.wait()

            # 4. Mux both streams in-memory into an MP4 container
            if video_frames:
                mp4_bytes = _mux_av_to_mp4(
                    video_frames=video_frames,
                    audio_samples=audio_buffer,
                    video_fps=config.fps,
                    audio_sample_rate=audio_sr,
                )
                yield mp4_bytes


# -----------------------------------------------------------------------------
# Standalone Test
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    print("[TEST] Initializing 5-second A/V MP4 stream test for Gemma 4 12B...")
    for idx, clip_bytes in enumerate(mp4stream(device_index=0, duration=5.0)):
        print(
            f"[BATCH {idx + 1}] Generated MP4: {len(clip_bytes)} bytes |"
            f" Valid Header: {clip_bytes[4:8] == b'ftyp'}"
        )
        if idx >= 1:
            break
