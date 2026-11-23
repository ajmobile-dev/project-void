#!/usr/bin/env python

import os
import sys
import time
import queue
import threading
import subprocess

class LiveStreamClient:
    def consume(self, av_frames: bytes):
        """Implement this method in your subclass to receive the complete,
        synchronized audio + video binary data segment from the FFmpeg engine.
        """
        pass

class SynchronizedLiveStreamRemuxer(threading.Thread):
    """Captures the native RTSP camera stream and remuxes it cleanly into a fully indexed,
    standalone, synchronized MP4 byte segment using a robust localized FFmpeg process.
    """

    def __init__(self, camera_ip, port, username, password):
        super().__init__()
        # Build the standard target RTSP stream connection URL profile cleanly
        self.rtsp_url = f"rtsp://{username}:{password}@{camera_ip}:{port}/cam/realmonitor?channel=1&subtype=0"
        self.stream_queue = queue.Queue(maxsize=2)
        self.running = True
        self.fatal_error = None

    def run(self):
        print(f"[FFmpeg-Bridge] Spawning background stream worker link for RTSP source...")

        while self.running:
            # -movflags frag_keyframe+empty_moov writes standalone, self-contained header blocks instantly.
            # -c copy mirrors the stream codecs natively with 0% CPU re-encoding overhead.
            command = [
                'ffmpeg',
                '-y',                           # Overwrite output handles automatically
                '-rtsp_transport', 'tcp',       # Force stable TCP packet delivery
                '-i', self.rtsp_url,            # Input target RTSP connection string
                '-t', '9.0',                    # Capture an absolute 9-second window
                '-c', 'copy',                   # Copy video/audio codecs directly without transcoding
                '-map', '0:v:0',                # Map primary video track channel
                '-map', '0:a:0',                # Map primary synchronized audio track channel
                '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
                '-f', 'mp4',                    # Enforce standardized MP4 formatting encapsulation
                'pipe:1'                        # Route the compiled binary output straight to stdout
            ]

            try:
                process = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE
                )

                # Capture the raw binary container array bytes from the output pipeline pipe
                stdout_data, stderr_data = process.communicate(timeout=15)

                if process.returncode != 0:
                    error_msg = stderr_data.decode('utf-8', errors='ignore')
                    raise RuntimeError(f"FFmpeg stream grab failed: {error_msg}")

                if len(stdout_data) > 0:
                    if self.stream_queue.full():
                        try:
                            self.stream_queue.get_nowait()
                        except queue.Empty:
                            pass
                    self.stream_queue.put(stdout_data)

                # Synchronized delay baseline to pace stream collection cycles cleanly
                time.sleep(0.5)

            except Exception as e:
                self.fatal_error = e
                self.running = False
                break

    # 🎯 FIX: Explicitly implement the missing stop method attribute
    def stop(self):
        self.running = False


class ProductionStreamProcessor:
    def __init__(self, camera_ip, port, username, password, client: LiveStreamClient):
        self.client = client
        self.camera_ip = camera_ip
        self.port = port
        self.username = username
        self.password = password
        self.stream_thread = None
        self.running = False

    def process_next_frames(self):
        # Supervisor check: If the background worker thread encounters a fatal exception, bubble it up to main
        if self.stream_thread and self.stream_thread.fatal_error:
            print("\n[FATAL SENSOR ERROR TRIPPED IN CAMERA RECOVERY LAYER]")
            raise self.stream_thread.fatal_error

        if self.stream_thread and not self.stream_thread.stream_queue.empty():
            try:
                av_frames = self.stream_thread.stream_queue.get_nowait()
                self.client.consume(av_frames)
            except queue.Empty:
                pass

    def run(self):
        self.running = True
        self.stream_thread = SynchronizedLiveStreamRemuxer(
            self.camera_ip,
            self.port,
            self.username,
            self.password
        )
        self.stream_thread.start()
        print("[System] Zero-split integrated multi-modal capture initialized via RTSP FFmpeg Bridge.")

        try:
            while self.running:
                self.process_next_frames()
                time.sleep(0.005)
        except KeyboardInterrupt:
            print("\n[System] Interrupted by user. Shutting down...")
        except Exception as fatal_exception:
            print(f"\n[CRITICAL PIPELINE EXCEPTION TRACE]: {fatal_exception}", file=sys.stderr)
            if self.stream_thread:
                self.stream_thread.stop()
            sys.exit(1)

        if self.stream_thread:
            self.stream_thread.stop()
            self.stream_thread.join()
        print("[System] Shutdown complete.")
