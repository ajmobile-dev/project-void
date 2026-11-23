#!/usr/bin/env python
import logging
import threading
import time
from typing import Protocol
import cv2


class FeedConsumer(Protocol):
    def consume(self, frame_data: bytes) -> None:
        ...


class RTSPEndpoint:
    def __init__(self, rtsp_url: str, consumer: FeedConsumer) -> None:
        """
        Initializes the RTSP endpoint with the stream URL and target consumer.

        :param rtsp_url: Full RTSP URL string (e.g., "rtsp://user:pass@192.168.1.50:554/stream1")
        :param consumer: An instance of FeedConsumer implementing consume(frame_data: bytes)
        """
        self.rtsp_url: str = rtsp_url
        self.consumer: FeedConsumer = consumer
        self._stop_event: threading.Event = threading.Event()
        self._thread: threading.Thread | None = None
        self.logger: logging.Logger = logging.getLogger(self.__class__.__name__)

    def start(self, blocking: bool = True) -> None:
        """
        Starts streaming frames from the RTSP camera to the consumer.

        :param blocking: If True, runs in the current thread. If False, spawns a background thread.
        """
        self._stop_event.clear()
        if blocking:
            self._stream_loop()
        else:
            self._thread = threading.Thread(target=self._stream_loop, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Signals the streaming loop to terminate and waits for cleanup."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)

    def _stream_loop(self) -> None:
        """Main capture loop that extracts image frames and pipes bytes to the consumer."""
        # CAP_FFMPEG is the most reliable backend for RTSP streams
        cap = cv2.VideoCapture(self.rtsp_url, cv2.CAP_FFMPEG)

        # Minimize internal frame buffering to reduce latency
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        if not cap.isOpened():
            self.logger.error(f"Failed to connect to RTSP stream: {self.rtsp_url}")
            return

        try:
            while not self._stop_event.is_set():
                ret, frame = cap.read()
                if not ret or frame is None:
                    self.logger.warning("Frame read failed or stream ended. Reconnecting...")
                    cap.release()
                    time.sleep(1.0)
                    cap = cv2.VideoCapture(self.rtsp_url, cv2.CAP_FFMPEG)
                    continue

                # Encode the raw numpy array (BGR) into JPEG format in memory
                success, encoded_image = cv2.imencode(".jpg", frame)
                if not success:
                    self.logger.warning("Failed to encode video frame.")
                    continue

                # Convert buffer to standard Python bytes and send to consumer
                self.consumer.consume(encoded_image.tobytes())
        finally:
            cap.release()


# Alias in case your calling code strictly imports 'RTSPEndpont'
RTSPEndpont = RTSPEndpoint