import math
import queue
import threading
import time
from typing import Any

import glfw
import numpy as np
import soundcard as sc
from OpenGL.GL import *


class WaveformVisualizerService:
    """A persistent background GUI visualizer service that exposes an execution hook
    to dynamically accept and play raw NumPy arrays.
    """

    def __init__(self, width: int = 1280, height: int = 720) -> None:
        self.width = width
        self.height = height

        # Thread-safe pipeline infrastructure
        self.audio_queue: queue.Queue[tuple[np.ndarray, int]] = queue.Queue()
        self.data_lock = threading.Lock()

        # Operational state vectors
        self.current_audio_data: np.ndarray | None = None
        self.playback_pointer = 0
        self.sample_rate = 44100
        self.chunk_size = 2048

        # Execution flags
        self.is_running = False
        self._window: Any = None

    def _load_next_buffer(self, data: np.ndarray, sample_rate: int) -> None:
        """Programmatically normalizes incoming array payloads inside the data lock."""
        with self.data_lock:
            self.sample_rate = sample_rate
            self.playback_pointer = 0

            # Safe handling for downstream ML pipelines or float16 representations
            if data.dtype == np.float16:
                data = data.astype(np.float32)

            # Normalize integers safely to standard floating point ranges (-1.0 to 1.0)
            if np.issubdtype(data.dtype, np.integer):
                max_val = np.iinfo(data.dtype).max
                self.current_audio_data = data.astype(np.float32) / max_val
            else:
                self.current_audio_data = data.astype(np.float32)

    def _audio_playback_worker(self) -> None:
        """Dedicated thread pool consumer handling real-time audio device ingestion."""
        try:
            speaker = sc.default_speaker()
            current_player = None
            active_channels = 1
            active_rate = self.sample_rate

            while self.is_running:
                # If nothing is currently playing, check for a new block submission
                if self.current_audio_data is None or self.playback_pointer >= len(
                    self.current_audio_data
                ):
                    try:
                        # Non-blocking pull with small timeout prevents thread exhaustion
                        next_matrix, next_rate = self.audio_queue.get(
                            timeout=0.05
                        )
                        self._load_next_buffer(next_matrix, next_rate)

                        # Re-instantiate the hardware player dynamically if shape signatures shift
                        if len(self.current_audio_data.shape) > 1:
                            channels = self.current_audio_data.shape[1]
                        else:
                            channels = 1

                        if (
                            current_player is None
                            or channels != active_channels
                            or next_rate != active_rate
                        ):
                            if current_player:
                                current_player.__exit__(None, None, None)
                            current_player = speaker.player(
                                samplerate=next_rate, channels=channels
                            )
                            current_player.__enter__()
                            active_channels = channels
                            active_rate = next_rate
                    except queue.Empty:
                        with self.data_lock:
                            self.current_audio_data = None
                        continue

                # Stream the micro-chunk payload to the default speaker
                with self.data_lock:
                    if self.current_audio_data is not None:
                        start_idx = self.playback_pointer
                        end_idx = start_idx + self.chunk_size
                        chunk = self.current_audio_data[start_idx:end_idx]
                        self.playback_pointer = end_idx

                if len(chunk) > 0 and current_player:
                    current_player.play(chunk)

            if current_player:
                current_player.__exit__(None, None, None)

        except Exception as e:
            print(f"Audio backend processing encountered a failure: {e}")

    def _get_rainbow_color(self, progress: float) -> tuple[float, float, float]:
        """Generates a smooth rainbow spectrum gradient (Red -> Green -> Blue -> Red)."""
        angle = progress * 6.0
        sector = int(angle) % 6
        fraction = angle - int(angle)

        if sector == 0:
            return 1.0, fraction, 0.0
        elif sector == 1:
            return 1.0 - fraction, 1.0, 0.0
        elif sector == 2:
            return 0.0, 1.0, fraction
        elif sector == 3:
            return 0.0, 1.0 - fraction, 1.0
        elif sector == 4:
            return fraction, 0.0, 1.0
        else:
            return 1.0, 0.0, 1.0 - fraction

    def _draw_complex_waveform(self) -> None:
        """Renders overlapping multi-colored waveforms using data-locked frame extraction."""
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        glLoadIdentity()

        with self.data_lock:
            current_ptr = self.playback_pointer
            audio_ref = self.current_audio_data

        # Render flat dark canvas frame if no audio memory is buffered
        if audio_ref is None:
            return

        window_size = 4096
        start_draw = max(0, current_ptr - window_size // 2)
        end_draw = min(len(audio_ref), start_draw + window_size)

        if end_draw <= start_draw:
            return

        if len(audio_ref.shape) > 1:
            display_chunk = audio_ref[start_draw:end_draw, 0]
        else:
            display_chunk = audio_ref[start_draw:end_draw]

        total_elements = len(display_chunk)
        if total_elements == 0:
            return

        # Layer 1: Core Primary Rainbow Waveform Trace
        glLineWidth(2.5)
        glBegin(GL_LINE_STRIP)
        for idx, sample in enumerate(display_chunk):
            progress = idx / total_elements
            r, g, b = self._get_rainbow_color(progress)
            glColor3f(r, g, b)
            glVertex2f(-1.0 + progress * 2.0, sample * 0.8)
        glEnd()

        # Layer 2: Phase-Shifted Complementary Overlap Trace
        glLineWidth(1.5)
        glBegin(GL_LINE_STRIP)
        for idx, sample in enumerate(display_chunk):
            progress = idx / total_elements
            r, g, b = self._get_rainbow_color((progress + 0.5) % 1.0)
            glColor3f(r * 0.6, g * 0.6, b * 0.6)
            y = sample * 0.5 * math.sin(idx * 0.02)
            glVertex2f(-1.0 + progress * 2.0, y)
        glEnd()

    def start(self) -> None:
        """Spins up the persistent display environment window.
        MUST be invoked from the script's core execution main thread.
        """
        if not glfw.init():
            raise RuntimeError("Failed to initialize system GLFW bindings.")

        self._window = glfw.create_window(
            self.width,
            self.height,
            "Persistent Multi-Color Waveform Service",
            None,
            None,
        )
        if not self._window:
            glfw.terminate()
            raise RuntimeError("Could not allocate system display window.")

        glfw.make_context_current(self._window)
        glfw.swap_interval(1)  # VSync alignment
        glClearColor(0.02, 0.02, 0.03, 1.0)

        self.is_running = True

        # Launch the underlying asynchronous device streaming loop
        playback_thread = threading.Thread(
            target=self._audio_playback_worker, daemon=True
        )
        playback_thread.start()

        print("Waveform Visualizer Service launched successfully.")

        # Central window interface loop running on primary thread
        while not glfw.window_should_close(self._window) and self.is_running:
            glfw.poll_events()
            self._draw_complex_waveform()
            glfw.swap_buffers(self._window)

        self.close()

    def play_audio(self, audio_data: np.ndarray, sample_rate: int) -> None:
        """Exposes a clean API hook allowing any external process loop
        to safely dump arrays down the processing queue.
        """
        if not self.is_running:
            raise RuntimeError(
                "Visualizer service instance has closed or has not yet been started."
            )
        self.audio_queue.put((audio_data, sample_rate))

    def close(self) -> None:
        """Safely disposes and cleans context hardware bindings."""
        self.is_running = False
        if self._window:
            glfw.destroy_window(self._window)
            glfw.terminate()
        print("Visualizer service context finalized safely.")


if __name__ == "__main__":
    # Instantiate the service structure instance
    service = WaveformVisualizerService()

    def application_simulation() -> None:
        """Simulates an external client workflow (e.g. LLM speech engine or API request worker)."""
        time.sleep(2.0)  # Allow the main window loop a moment to mount textures
        print("[Client Thread] Simulating external raw audio submissions...")

        # Generate a dummy synthetic 440Hz sine wave payload
        sample_rate = 44100
        duration = 3.0
        t = np.linspace(
            0, duration, int(sample_rate * duration), endpoint=False
        )
        synthetic_wave = 0.5 * np.sin(2 * np.pi * 440 * t)

        # Pipe the synthetic array to the visualization surface
        print("[Client Thread] Dispatching 440Hz wave chunk...")
        service.play_audio(synthetic_wave, sample_rate)

    # Boot application logic threads safely on background blocks
    client_thread = threading.Thread(
        target=application_simulation, daemon=True
    )
    client_thread.start()

    # Initialize display window loop on primary execution stack
    service.start()
