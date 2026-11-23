#!/usr/bin/env python

import logging
import threading
import time
from dataclasses import dataclass
from typing import Generator, Optional
import cv2
#from _face_utils import FaceDetector
# Configure structured logging for production observability
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("CameraStreamer")

@dataclass(frozen=True)
class CameraConfig:
    """Configuration profile optimized for Logitech C922 and BRIO hardware capabilities."""
    device_index: int
    width: int = 432        # 1080p default (BRIO supports up to 4K, C922 up to 1080p)
    height: int = 240
    fps: int = 30            # Standard production frame rate
    jpeg_quality: int = 80   # Compression trade-off balance for streaming bytes

class ProductionCameraStreamer:
    """
    Thread-safe camera controller that handles frame ingestion in a background thread
    to decouple hardware I/O constraints from the streaming consumption rate.
    """
    def __init__(self, config: CameraConfig):
        self.config = config
        self._cap: Optional[cv2.VideoCapture] = None
        self._running = False
        self._lock = threading.Lock()
        self._latest_frame: Optional[bytes] = None
        self._worker_thread: Optional[threading.Thread] = None

    def stream(device_index: int = 0) -> Generator[bytes, None, None]:
        """
        Production-grade generator function yielding raw JPEG bytes.
        Automatically handles setup, thread pacing, and cleanup via context tracking.
        """
        config = CameraConfig(device_index=device_index)

        with ProductionCameraStreamer(config) as streamer:
            logger.info(f"Stream generation started for camera index {device_index}")
            last_yield_time = 0.0
            frame_interval = 1.0 / config.fps

            while True:
                current_time = time.time()
                # Enforce consumer pacing matching the hardware FPS target
                if current_time - last_yield_time >= frame_interval:
                    frame = streamer.get_frame()
                    if frame is not None:
                        yield frame
                        last_yield_time = current_time
                    else:
                        # Warmup period wait state
                        time.sleep(0.01)
                else:
                    # Sleep briefly to surrender execution time slice
                    time.sleep(0.001)



    def _initialize_hardware(self) -> None:
        """Configures the OS-level video capture API backend."""
        # Using V4L2 for Linux or DSHOW for Windows provides faster initialization and proper control
        backend = cv2.CAP_ANY 
        self._cap = cv2.VideoCapture(self.config.device_index, backend)
        
        if not self._cap.isOpened():
            raise RuntimeError(f"Failed to open camera at index {self.config.device_index}")

        # Request MJPEG encoding from the hardware level for high throughput on USB buses
        self._cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.width)
        self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.height)
        self._cap.set(cv2.CAP_PROP_FPS, self.config.fps)
        
        logger.info(
            f"Hardware initialized successfully. Resolution: {self.config.width}x{self.config.height} @ {self.config.fps}FPS"
        )

    def start(self) -> None:
        """Starts the background frame capture loop."""
        with self._lock:
            if self._running:
                return
            self._initialize_hardware()
            self._running = True
            self._worker_thread = threading.Thread(target=self._capture_loop, daemon=True)
            self._worker_thread.start()
            logger.info("Background capture thread dispatched.")

    def _capture_loop(self) -> None:
        """Continuous frame ingestion loop tracking hardware health."""
        encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), self.config.jpeg_quality]
        
        while self._running:
            ret, frame = self._cap.read()
            if not ret:
                logger.warning("Blank frame grabbed or hardware disconnected. Attempting to recover...")
                time.sleep(0.5)
                continue

            # Encode frame to JPEG memory buffer
            success, buffer = cv2.imencode('.jpg', frame, encode_param)
            if success:
                frame_bytes = buffer.tobytes()
                with self._lock:
                    self._latest_frame = frame_bytes
            
            # Prevent CPU thrashing if hardware returns faster than requested FPS
            time.sleep(1 / self.config.fps)

    def get_frame(self) -> Optional[bytes]:
        """Thread-safe access to the latest encoded byte frame."""
        with self._lock:
            return self._latest_frame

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
            logger.info("Camera resources released cleanly.")

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()


def stream(device_index: int = 0) -> Generator[bytes, None, None]:
    """
    Production-grade generator function yielding raw JPEG bytes.
    Automatically handles setup, thread pacing, and cleanup via context tracking.
    """
    config = CameraConfig(device_index=device_index)
    
    with ProductionCameraStreamer(config) as streamer:
        logger.info(f"Stream generation started for camera index {device_index}")
        last_yield_time = 0.0
        frame_interval = 1.0 / config.fps

        while True:
            current_time = time.time()
            # Enforce consumer pacing matching the hardware FPS target
            if current_time - last_yield_time >= frame_interval:
                frame = streamer.get_frame()
                if frame is not None:
                    yield frame
                    last_yield_time = current_time
                else:
                    # Warmup period wait state
                    time.sleep(0.01)
            else:
                # Sleep briefly to surrender execution time slice
                time.sleep(0.001)


if __name__ == "__main__":

    for frame in stream(device_index=3):
        print(type(frame))
