#!/usr/bin/env python3

from delores_paths import document
import json
import argparse, sys
from typing import Generator
import queue  # <-- Python's built-in thread-safe FIFO queue (no pip install needed)

import numpy

from inference_utils import *
# ---------------------------------------------------------
# Argument and Initialization Boilerplate
# ---------------------------------------------------------
try:
    text = "SYSTEM,. what time is it?"
    pattern = r"^system[^\w]*"
    re.search(pattern.lower(), text.lower())
    text = re.sub(pattern.lower(), "", text.lower())

    parser = argparse.ArgumentParser()
    parser.add_argument("-audio_input", "--audio_input", action="store_true")
    parser.add_argument("-user", "--user_name", type=str, default="user", help="your name")
    parser.add_argument("-v", "--voice", type=str, default="alba", help="system voice")
    parser.add_argument("-u", "--pyro_host", type=str, required=True, help="pyro url")
    parser.add_argument(
        "-f",
        "--face_pyro_host",
        type=str,
        default=None,
        help="Pyro5 URI for the voice2face LivePortrait server (default: no face; voice only, blank avatar panel)",
    )
    parser.add_argument(
        "-conv",
        "--conversation_host",
        type=str,
        default="",
        help="Pyro5 URI of the conversation service (default: PYRO:conversation@ the same host as --pyro_host)",
    )
    parser.add_argument(
        "-cid",
        "--client_id",
        type=str,
        default="",
        help="name of this device; each device has its own conversation (default: <hostname>-v6)",
    )
    parser.add_argument("-i", "--instruction_path", type=str, required=True, help="pyro instruction path")
    parser.add_argument("-mxt", "--max_output_tokens", type=int, default=0,
                        help="cap on reply tokens; 0 (default) = the broker's session default, set per host in its init file")
    parser.add_argument("-temp", "--temperature", type=float, default=0.55, help="temperature")
    parser.add_argument("-cd", "--chat_disabled", action="store_true")
    parser.add_argument("-s", "--streaming_audio", action="store_true")
    parser.add_argument("-no_inference", "--no_inference", action="store_true")
    parser.add_argument(
        "-pb",
        "--prebuffer_seconds",
        type=float,
        default=2.5,
        help="Client-side RAM avatar jitter buffer in seconds (2.0 to 4.0)",
    )
    parser.add_argument(
        "-bi",
        "--barge_in",
        choices=["auto", "on", "off"],
        default="auto",
        help="talk over the voice to stop it. auto: only when microphone and speaker are one USB device that cancels its "
        "own echo (a speakerphone or headset); otherwise the microphone is muted while the voice speaks, as before. Voice only.",
    )
    args = parser.parse_args()
    args.voice = args.voice.lower()

    face_enabled: bool = bool(args.face_pyro_host)
    return_audio: bool = True
    do_inference: bool = not args.no_inference
    chat_enabled: bool = not args.chat_disabled
    clear_console()
except Exception as e:
    print(f"error parsing arguments: {e}")
    sys.exit(1)

from io import BytesIO
import _audio
import mimetypes
from _face_utils_v2 import FaceIDService
from barge_in import BargeIn, cancels_its_own_echo
from drop_lines import DropLines, sniff
from speech_player import SpeechPlayer
from conversation.client import ConversationClient, conversation_uri
import socket
from _webcam_utils import stream
import fitz
import numpy as np
from PIL import Image
import Pyro5.api
import sounddevice as sd
import soundfile as sf
from speech2textListener import (
    AudioData,
    SentenceIsolatedTranscriber,
    TranscriptionEndpoint,
)

import torch
from webcam_discovery import get_webcams
import sound_system

# Match Pyro5 serializer and traceback config with voice2face.py
Pyro5.api.config.SERIALIZER = "marshal"
Pyro5.api.config.DETAILED_TRACEBACK = True


def collect_echoed_audio_stream_to_bytes(
    audio_stream: Generator[np.ndarray, None, None],
    sample_rate: int = 24000,
    as_wav: bool = True,
    echo_delay: float | None = 0.045,
    echo_decay: float = 0.5,
) -> bytes:
    chunks: list[np.ndarray] = [
        np.asarray(chunk, dtype=np.float32).flatten()
        for chunk in audio_stream
        if chunk is not None and len(chunk) > 0
    ]

    if not chunks:
        return b""

    complete_audio = np.concatenate(chunks)

    # Apply `_audio.add_echo` directly on the NumPy array before WAV serialization
    if echo_delay is not None and echo_delay > 0:
        complete_audio = _audio.add_echo(
            complete_audio, sample_rate, delay_seconds=echo_delay, decay=echo_decay
        ).astype(np.float32)

    if not as_wav:
        return complete_audio.tobytes()

    wav_buf = BytesIO()
    sf.write(wav_buf, complete_audio, sample_rate, format="WAV", subtype="FLOAT")
    return wav_buf.getvalue()



def collect_audio_stream_to_bytes(
    audio_stream: Generator[np.ndarray, None, None],
    sample_rate: int = 24000,
    as_wav: bool = True,
) -> bytes:
    """
    Drains a Generator[np.ndarray, None, None] into a single contiguous
    in-memory audio byte buffer (WAV-formatted by default so sample rate
    metadata is preserved for sf.read() in LP_voice2face.py).
    """
    chunks: list[np.ndarray] = [
        np.asarray(chunk, dtype=np.float32).flatten()
        for chunk in audio_stream
        if chunk is not None and len(chunk) > 0
    ]

    if not chunks:
        return b""

    complete_audio = np.concatenate(chunks)

    if not as_wav:
        return complete_audio.tobytes()

    wav_buf = BytesIO()
    sf.write(wav_buf, complete_audio, sample_rate, format="WAV", subtype="FLOAT")
    return wav_buf.getvalue()


class SceneFaceIDService(FaceIDService):
    """FaceIDService that also remembers who was recognised, for the conversation's [scene] line."""

    def __init__(self, *args, **kwargs):
        self._seen: set[str] = set()
        self._seen_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def _match_face(self, *args, **kwargs):
        name, color = super()._match_face(*args, **kwargs)
        if name != "Unknown":
            with self._seen_lock:
                self._seen.add(str(name))
        return name, color

    def take_present(self) -> list[str]:
        """Names recognised since the last call."""
        with self._seen_lock:
            names = sorted(self._seen)
            self._seen.clear()
            return names


id_service: SceneFaceIDService = SceneFaceIDService()

system_online = True
# One voice turn at a time in this client. The camera also pauses while a turn is running.
turn_lock: threading.Lock = threading.Lock()


def persona_for_broker() -> dict:
    """The persona file as it is now, with this client's settings. The file is the source of truth: it is
    read again before every turn, so slider and hand edits reach the model before it answers.
    No timestamp here: the broker adds the time to each message and keeps this block cacheable."""
    _s = _load_instructions(args.instruction_path)
    _s.setdefault("your_designation", args.voice)
    if args.max_output_tokens > 0:
        _s.setdefault("max_output_tokens", args.max_output_tokens)
    _s.setdefault(
        "conversation_format",
        "Your system_memory and chat_history are the conversation that follows. "
        "Your LIVE_VIDEO_FEED_DATA are its [perception camera ...] lines.",
    )
    return _s


# The broker keeps the chat history (custom_libs/conversation); this client only sends new input.
conversation: ConversationClient = ConversationClient(
    args.conversation_host or conversation_uri(args.pyro_host),
    client_id=args.client_id or f"{socket.gethostname().lower()}-v6",
    persona=persona_for_broker,
    options={
        "assistant_name": args.voice,
        "user_name": args.user_name,
        "temperature": args.temperature,
        **({"max_new_tokens": args.max_output_tokens} if args.max_output_tokens > 0 else {}),
    },
)
EMOTION_PRESETS = {
    "neutral": {"temperature": 0.72, "speed": 1.00, "top_p": 0.85},
    "happy": {"temperature": 0.85, "speed": 1.08, "top_p": 0.90},
    "excited": {"temperature": 0.90, "speed": 1.14, "top_p": 0.92},
    "sad": {"temperature": 0.55, "speed": 0.88, "top_p": 0.75},
    "angry": {"temperature": 0.90, "speed": 1.16, "top_p": 0.85},
    "calm": {"temperature": 0.60, "speed": 0.92, "top_p": 0.80},
}

# ---------------------------------------------------------
# Dynamic Personality Traits Master Configuration
# ---------------------------------------------------------
available_traits: list[str] = [
    "verbosity",
    "openness",
    "concientiousness",
    "extraversion",
    "agreeableness",
    "neuroticism",
    "aggression",
]
avaliable_traits: list[str] = available_traits  # Alias for exact naming match

# Universal Qt6 Import (PyQt6 / PySide6)
try:
    from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal as Signal
    from PyQt6.QtGui import (
        QCloseEvent,
        QColor,
        QFont,
        QIcon,
        QImage,
        QKeySequence,
        QPainter,
        QPainterPath,
        QPen,
        QPixmap,
        QShortcut,
        QTextCursor,
    )
    from PyQt6.QtWidgets import (
        QApplication,
        QComboBox,
        QFrame,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSlider,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
    from PySide6.QtGui import (
        QCloseEvent,
        QColor,
        QFont,
        QIcon,
        QImage,
        QKeySequence,
        QPainter,
        QPainterPath,
        QPen,
        QPixmap,
        QShortcut,
        QTextCursor,
    )
    from PySide6.QtWidgets import (
        QApplication,
        QComboBox,
        QFrame,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSlider,
        QVBoxLayout,
        QWidget,
    )


def _load_instructions(instruction_path: str | Path) -> dict:
    return json.loads(open(instruction_path, "r").read().strip())


def get_instructions_and_schema(instruction_json_path: str | Path, instruction_schema_path: str | Path) -> list[dict]:
    _s = _load_instructions(instruction_json_path)
    _s.setdefault("your_designation", args.voice)
    if args.max_output_tokens > 0:
        _s.setdefault("max_output_tokens", args.max_output_tokens)
    _s.setdefault("current_time", get_llm_readable_timestamp_cleaned())
    _s.setdefault("output_format_schema", _load_instructions(instruction_schema_path))
    return system_instruction(_s)


def get_instructions(instruction_path: str | Path
                     ) -> list[dict]:
    _s = _load_instructions(instruction_path)
    _s.setdefault("your_designation", args.voice)
    if args.max_output_tokens > 0:
        _s.setdefault("max_output_tokens", args.max_output_tokens)
    _s.setdefault("current_time", get_llm_readable_timestamp_cleaned())
    return system_instruction(_s)


filter_system = AudioEchoFilter(similarity_threshold=0.8)
"""
name_detector_instructions_path: str = (document("name_detector_consice.json"))
name_detector_instructions = _load_instructions(name_detector_instructions_path)
name_detector_instructions.setdefault("target_name", args.voice)
name_detector_instructions = system_instruction(name_detector_instructions)
"""
# ---------------------------------------------------------
# Stylesheet (Terminal / Dark Obsidian)
# ---------------------------------------------------------
DARK_STYLESHEET = """
QWidget {
    background-color: #000000;
    color: #e5e5e5;
    font-family: "DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", monospace;
    font-size: 13px;
}
QFrame.panel {
    background-color: #020202;
    border: 1px solid #202020;
    border-radius: 0px;
}
QLabel.panel-title {
    color: #00e5ff;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
    padding: 6px 10px;
}
QPlainTextEdit {
    background-color: transparent;
    color: #e5e5e5;
    border: 1px solid #202020;
    selection-background-color: #333333;
    selection-color: #ffffff;
    padding: 10px;
    font-size: 13px;
}
QSlider::groove:vertical {
    background: #0f0f0f;
    width: 6px;
    border: 1px solid #222222;
}
QSlider::sub-page:vertical {
    background: #0f0f0f;
}
QSlider::add-page:vertical {
    background: #00e5ff;
}
QSlider::handle:vertical {
    background: #111111;
    border: 1px solid #00e5ff;
    height: 14px;
    margin: 0 -8px;
}
QSlider::handle:vertical:hover {
    background: #00e5ff;
    border: 1px solid #ffffff;
}
QComboBox {
    background-color: #0a0a0a;
    color: #e5e5e5;
    border: 1px solid #252525;
    padding: 4px 8px;
    font-size: 11px;
}
QComboBox QAbstractItemView {
    background-color: #080808;
    color: #e5e5e5;
    selection-background-color: #252525;
    border: 1px solid #252525;
}
QPushButton {
    background-color: #0d0d0d;
    color: #e5e5e5;
    border: 1px solid #252525;
    padding: 4px 10px;
    font-size: 11px;
}
QPushButton:hover {
    background-color: #1a1a1a;
    border-color: #404040;
}
QScrollBar:vertical, QScrollBar:horizontal {
    background: #050505;
    border: 1px solid #1a1a1a;
}
QScrollBar:vertical {
    width: 10px;
}
QScrollBar:horizontal {
    height: 8px;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #252525;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #404040;
}
"""


def extract_pdf_text(pdf_path: str, max_chars: int = 1_000_000) -> str:
    # was 30,000: long PDFs were cut silently; the broker condenses what is too big for its context
    """Extracts raw text stream across all pages in the PDF."""
    doc = fitz.open(pdf_path)
    text_parts = []
    for page_idx, page in enumerate(doc):
        page_text = page.get_text("text").strip()
        if page_text:
            text_parts.append(f"--- [PAGE {page_idx + 1}] ---\n{page_text}")
    full_document = "\n\n".join(text_parts)
    return full_document[:max_chars]


def read_text_file(path: str, max_bytes: int = 2_000_000) -> str | None:
    """The text of a plain-text file of any name (.spec, .log, .md, code ...) or a Word .docx; None if it isn't text.
    Longer than max_bytes: the beginning."""
    if path.lower().endswith(".docx"):
        import docx
        return "\n".join(p.text for p in docx.Document(path).paragraphs)
    with open(path, "rb") as f:
        data = f.read(max_bytes)
    if b"\x00" in data[:8192]:
        return None
    text = data.decode("utf-8", "replace")
    return None if text.count("\ufffd") > max(8, len(text) // 100) else text


# ---------------------------------------------------------
# Webcam, Avatar & Drop Target Widgets
# ---------------------------------------------------------
class WebcamWidget(QFrame):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "panel")
        self.pixmap = None
        self.is_paused = False
        self.is_off = True

    def set_frame(self, frame_bytes: bytes):
        if frame_bytes and not self.is_paused and not self.is_off:
            image = QImage.fromData(frame_bytes)
            if not image.isNull():
                self.pixmap = QPixmap.fromImage(image)
                self.update()

    def set_paused(self, paused: bool):
        self.is_paused = paused
        self.update()

    def set_off(self, off: bool):
        self.is_off = off
        if off:
            self.pixmap = None
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()

        if not self.is_off and self.pixmap and not self.pixmap.isNull():
            scaled = self.pixmap.scaled(
                w - 24,
                h - 75,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            px = (w - scaled.width()) // 2
            py = 35 + ((h - 75) - scaled.height()) // 2
            painter.drawPixmap(px, py, scaled)
        else:
            painter.setPen(QPen(QColor(30, 30, 30), 1))
            for k in range(0, w + h, 25):
                painter.drawLine(k, 35, k - h, h - 35)

            painter.setPen(QPen(QColor(110, 110, 110)))
            painter.setFont(QFont("monospace", 10))
            msg = "[CAMERA FEED DISABLED / OFF]" if self.is_off else "[STANDBY]"
            painter.drawText(0, 35, w, h - 75, Qt.AlignmentFlag.AlignCenter, msg)


class AvatarViewportWidget(QFrame):
    """Wayland-safe 2D QPainter viewport for streaming LivePortrait JPEG frames."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "panel")
        self.pixmap = None
        self.fps = 0.0
        self._frame_count = 0
        self._last_fps_time = time.time()

    def set_frame(self, frame_bytes: bytes):
        if not frame_bytes:
            return
        image = QImage.fromData(frame_bytes)
        if not image.isNull():
            self.pixmap = QPixmap.fromImage(image)
            self._frame_count += 1
            now = time.time()
            elapsed = now - self._last_fps_time
            if elapsed >= 0.5:
                self.fps = self._frame_count / elapsed
                self._frame_count = 0
                self._last_fps_time = now
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()
        draw_y = 32
        draw_h = h - 44

        if self.pixmap and not self.pixmap.isNull():
            scaled = self.pixmap.scaled(
                w - 20,
                draw_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            px = (w - scaled.width()) // 2
            py = draw_y + (draw_h - scaled.height()) // 2
            painter.drawPixmap(px, py, scaled)
        else:
            painter.setPen(QPen(QColor(25, 25, 25), 1))
            for k in range(0, w + h, 25):
                painter.drawLine(k, draw_y, k - h, h - 12)

            if face_enabled:  # without a face host nothing will ever stream: leave the panel blank
                painter.setPen(QPen(QColor(0, 229, 255, 110)))
                painter.setFont(QFont("monospace", 10))
                painter.drawText(
                    0,
                    draw_y,
                    w,
                    draw_h,
                    Qt.AlignmentFlag.AlignCenter,
                    "[AVATAR LINK STANDBY // AWAITING AUDIO STREAM]",
                )

        # Draw subtle neon cyan HUD corner brackets
        pen = QPen(QColor("#00e5ff"))
        pen.setWidth(2)
        painter.setPen(pen)
        m, c = 10, 12
        painter.drawLine(m, draw_y, m + c, draw_y)
        painter.drawLine(m, draw_y, m, draw_y + c)
        painter.drawLine(w - m - c, draw_y, w - m, draw_y)
        painter.drawLine(w - m, draw_y, w - m, draw_y + c)
        bot_y = h - 10
        painter.drawLine(m, bot_y, m + c, bot_y)
        painter.drawLine(m, bot_y - c, m, bot_y)
        painter.drawLine(w - m - c, bot_y, w - m, bot_y)
        painter.drawLine(w - m, bot_y - c, w - m, bot_y)


class DropAreaWidget(QFrame):
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "panel")
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile()
        ]
        if paths:
            self.files_dropped.emit(paths)
        event.acceptProposedAction()


# ---------------------------------------------------------
# Main UI Platform Implementation
# ---------------------------------------------------------
class UIModelClient(QMainWindow):
    sig_update_text = Signal(str)
    sig_camera_frame = Signal(bytes)
    sig_avatar_frame = Signal(bytes)
    sig_audio_chunk = Signal(np.ndarray)
    speakers: sound_system.Speakers = sound_system.Speakers()
    from tts_server import TTSServer
    tts_streamer: TTSServer = TTSServer()

    def __init__(self, json_path: str, pyro_host: str):
        super().__init__()
        self.window_is_open = True
        self.json_path = os.path.abspath(json_path)
        self.pyro_host = pyro_host

        self.available_traits: list[str] = list(available_traits)
        self.json_data = None
        self.personality_data: dict[str, int] = {}
        self.load_data()

        # Fixed Window Metrics
        self.setFixedSize(1385, 946)
        self.setWindowTitle("PROJECT DELORES // MASTER NEURAL WORKSPACE")
        self.setStyleSheet(DARK_STYLESHEET)
        self.motion_jpeg_buffer: list[bytes] = []

        self.dropped_files = []
        self.camera_list: list[tuple[str, int]] = get_webcams()
        self.active_stream = None
        self.stream_active_index = -1
        self.stream_paused = False
        self.is_muted = _audio.is_mic_muted()
        self.player = SpeechPlayer(self.tts_streamer)
        self.barge: BargeIn | None = None
        if not face_enabled and use_barge_in():
            self.barge = BargeIn(self.player, conversation.interrupt,
                                 notify=lambda text: self.update_text("system", f"[{text}]"))
        print(f"barge-in: {'on' if self.barge else 'off'}")

        self.drop_lines = DropLines(document("drop_lines.json"))
        self.slider_labels: dict[str, QLabel] = {}
        self.slider_widgets: dict[str, QSlider] = {}

        self.init_ui()

        # Bind Ctrl+C inside the GUI window (copies text if selected, otherwise exits)
        self.exit_shortcut = QShortcut(QKeySequence("Ctrl+C"), self)
        self.exit_shortcut.activated.connect(self._handle_ctrl_c_shortcut)

        # Connect Thread-safe Signals
        self.sig_update_text.connect(self._on_text_received)
        self.sig_camera_frame.connect(self.webcam_viewport.set_frame)
        self.sig_avatar_frame.connect(self.avatar_viewport.set_frame)

        self.video_inflight = threading.Lock()
        if do_inference:
            threading.Thread(target=self._restore_chat_pane, daemon=True).start()

    def _restore_chat_pane(self, limit: int = 40) -> None:
        """Opens (or resumes) this device's conversation and shows its recent dialogue."""
        try:
            rows = [e for e in conversation.history(0, 100_000)
                    if e["kind"] in ("UTTERANCE", "REPLY") and e["status"] in ("COMMITTED", "INTERRUPTED") and e["text"]]
            for e in rows[-limit:]:
                self.update_text(e["actor"], e["text"])
        except Exception as e:
            self.report_error("conversation service", e)

    def report_error(self, what: str, e: BaseException) -> None:
        print(f"[{what}] {type(e).__name__}: {e}", file=sys.stderr)
        self.update_text("system", f"[{what} failed] {e}")

    def play_avatar_stream_buffered(
            self, wav_bytes: bytes, prebuffer_frames: int = 12
    ) -> None:
        """
        Streams (jpeg_bytes, pcm_slice_bytes, idx) from the talking-head server using
        a producer-consumer jitter buffer with clean PortAudio drain on finish.
        """
        if not wav_bytes:
            return

        playback_queue: queue.Queue = queue.Queue()
        preroll_event = threading.Event()

        def _network_producer():
            count = 0
            try:
                with Pyro5.api.Proxy(args.face_pyro_host) as face_proxy:
                    for packet in face_proxy.convert2face(wav_bytes):
                        playback_queue.put(packet)
                        count += 1
                        if count >= prebuffer_frames and not preroll_event.is_set():
                            preroll_event.set()
            except Exception as e:
                print(f"[Avatar Stream Producer Error]: {e}", file=sys.stderr)
            finally:
                playback_queue.put(None)
                preroll_event.set()

        producer = threading.Thread(target=_network_producer, daemon=True)
        producer.start()

        preroll_event.wait(timeout=15.0)

        _audio.mute(True)
        try:
            with sd.OutputStream(
                    samplerate=16000,
                    channels=1,
                    blocksize=0,
                    dtype="float32",
                    latency=0.12,
            ) as audio_out:
                wrote_any = False
                while True:
                    packet = playback_queue.get()
                    if packet is None:
                        break
                    jpeg_bytes, pcm_slice_bytes, frame_idx = packet
                    self.sig_avatar_frame.emit(jpeg_bytes)
                    if pcm_slice_bytes:
                        pcm_np = np.frombuffer(pcm_slice_bytes, dtype=np.float32)
                        if len(pcm_np) > 0:
                            audio_out.write(pcm_np)
                            self.sig_audio_chunk.emit(pcm_np)
                            wrote_any = True
                if wrote_any:
                    # Flush PortAudio ring buffer so final syllables are never clipped
                    audio_out.write(np.zeros(2400, dtype=np.float32))
        finally:
            _audio.mute(False)
            producer.join(timeout=2.0)

    def stream_sentences_to_avatar(
        self,
        sentences,
        voice: str,
        prebuffer_seconds: float = 2.5,
    ) -> str:
        """
        Full-duplex, Pyro5 thread-safe streaming pipeline with FPS-agnostic audio-clock
        jitter buffering (compatible with both 25 FPS Ditto and 60 FPS Audio2Face-3D).

        sentences: a callable that returns the reply's sentence iterator. It is called in the reader
        thread, because Pyro5 proxies belong to the thread that uses them.
        """
        t_turn_start = time.perf_counter()
        collected_sentences: list[str] = []
        tts_sr = int(getattr(self.tts_streamer, "sample_rate", 24000))
        target_batch_samples = int(round(tts_sr * 0.20))

        client_buf_sec = float(np.clip(prebuffer_seconds, 0.25, 4.0))
        wan_batch_size = 5

        sentence_queue: queue.Queue[str | None] = queue.Queue()
        playback_queue: queue.Queue[tuple[bytes, bytes, int] | None] = queue.Queue()
        client_preroll_ready = threading.Event()
        stop_event = threading.Event()
        worker_errors: list[BaseException] = []
        stats = {"received_frames": 0, "received_sec": 0.0}

        def _llm_reader():
            reply = None
            try:
                reply = sentences()
                for sentence in reply:
                    if stop_event.is_set():
                        break
                    clean = sentence.strip()
                    if not clean:
                        continue
                    collected_sentences.append(clean)
                    self.update_text(voice, clean)
                    sentence_queue.put(clean)
            except BaseException as exc:
                worker_errors.append(exc)
            finally:
                if reply is not None and hasattr(reply, "close"):
                    reply.close()
                sentence_queue.put(None)

        def _sentence_queue_iter():
            while not stop_event.is_set():
                item = sentence_queue.get()
                if item is None:
                    break
                yield item

        with Pyro5.api.Proxy(args.face_pyro_host) as ctrl_proxy:
            session_id = ctrl_proxy.start_session(
                emotion="neutral",
                prebuffer_seconds=min(0.4, client_buf_sec),
            )

            def _audio_pusher():
                pending: list[np.ndarray] = []
                pending_len = 0
                try:
                    with Pyro5.api.Proxy(args.face_pyro_host) as push_proxy:
                        pcm_gen = self.tts_streamer.stream(
                            _sentence_queue_iter(),
                            voice,
                            split_clauses=False,
                        )
                        for pcm_chunk in pcm_gen:
                            if stop_event.is_set():
                                break
                            arr = np.asarray(pcm_chunk, dtype=np.float32).flatten()
                            if arr.size == 0:
                                continue
                            pending.append(arr)
                            pending_len += arr.size

                            while pending_len >= target_batch_samples:
                                merged = np.concatenate(pending)
                                send_buf = merged[:target_batch_samples]
                                leftover = merged[target_batch_samples:]
                                pending = [leftover] if leftover.size > 0 else []
                                pending_len = leftover.size
                                push_proxy.push_audio_chunk(
                                    session_id,
                                    send_buf.tobytes(),
                                    sample_rate=tts_sr,
                                    is_last=False,
                                )

                        tail_bytes = (
                            np.concatenate(pending).tobytes()
                            if pending_len > 0
                            else b""
                        )
                        push_proxy.push_audio_chunk(
                            session_id,
                            tail_bytes,
                            sample_rate=tts_sr,
                            is_last=True,
                        )
                except BaseException as exc:
                    worker_errors.append(exc)
                    try:
                        with Pyro5.api.Proxy(args.face_pyro_host) as abort_proxy:
                            abort_proxy.abort_session(session_id)
                    except Exception:
                        pass

            def _net_puller():
                try:
                    with Pyro5.api.Proxy(args.face_pyro_host) as pull_proxy:
                        # Only fall back to legacy signature if batch_size arg itself is rejected
                        try:
                            stream_iter = iter(
                                pull_proxy.stream_session_frames(
                                    session_id, batch_size=wan_batch_size
                                )
                            )
                            first_item = next(stream_iter, None)
                        except TypeError as te:
                            if "batch_size" not in str(te):
                                raise
                            stream_iter = iter(pull_proxy.stream_session_frames(session_id))
                            first_item = next(stream_iter, None)

                        def _enqueue_item(item):
                            if item is None:
                                return
                            if (
                                isinstance(item, (list, tuple))
                                and len(item) > 0
                                and isinstance(item[0], (list, tuple))
                            ):
                                batch = item
                            else:
                                batch = [item]
                            for pkt in batch:
                                playback_queue.put(pkt)
                                stats["received_frames"] += 1
                                pcm_b = pkt[1] if len(pkt) > 1 else b""
                                stats["received_sec"] += len(pcm_b) / (4.0 * 16000.0)
                                if (
                                    stats["received_sec"] >= client_buf_sec
                                    and not client_preroll_ready.is_set()
                                ):
                                    client_preroll_ready.set()

                        if first_item is not None and not stop_event.is_set():
                            _enqueue_item(first_item)
                            for item in stream_iter:
                                if stop_event.is_set():
                                    break
                                _enqueue_item(item)
                except BaseException as exc:
                    worker_errors.append(exc)
                finally:
                    playback_queue.put(None)
                    client_preroll_ready.set()

            llm_thread = threading.Thread(target=_llm_reader, daemon=True)
            pusher_thread = threading.Thread(target=_audio_pusher, daemon=True)
            puller_thread = threading.Thread(target=_net_puller, daemon=True)
            llm_thread.start()
            pusher_thread.start()
            puller_thread.start()

            try:
                client_preroll_ready.wait(timeout=25.0)
                ttfa = time.perf_counter() - t_turn_start
                print(
                    f"[Avatar Jitter Buffer] Primed {stats['received_frames']} frames "
                    f"({stats['received_sec']:.2f}s) in client RAM | TTFA={ttfa:.2f}s"
                )

                played_frames = 0
                underrun_stalls = 0
                wrote_any_audio = False
                with sd.OutputStream(
                    samplerate=16000,
                    channels=1,
                    blocksize=0,
                    dtype="float32",
                    latency=0.12,
                ) as audio_out:
                    while True:
                        try:
                            packet = playback_queue.get_nowait()
                        except queue.Empty:
                            t_wait = time.perf_counter()
                            packet = playback_queue.get()
                            if packet is not None and (time.perf_counter() - t_wait) > 0.04:
                                underrun_stalls += 1
                        if packet is None:
                            break
                        jpeg_bytes, pcm_slice_bytes, _idx = packet
                        self.sig_avatar_frame.emit(jpeg_bytes)
                        if pcm_slice_bytes:
                            pcm_np = np.frombuffer(
                                pcm_slice_bytes, dtype=np.float32
                            )
                            if pcm_np.size > 0:
                                audio_out.write(pcm_np)
                                self.sig_audio_chunk.emit(pcm_np)
                                wrote_any_audio = True
                        played_frames += 1

                    if wrote_any_audio:
                        # Drain 150ms of PortAudio output buffer before closing stream
                        audio_out.write(np.zeros(2400, dtype=np.float32))

                print(
                    f"[Avatar Jitter Buffer] Turn complete: {played_frames} frames played | "
                    f"WAN stalls={underrun_stalls}"
                )
            except BaseException:
                stop_event.set()
                try:
                    ctrl_proxy.abort_session(session_id)
                except Exception:
                    pass
                raise
            finally:
                stop_event.set()
                llm_thread.join(timeout=5.0)
                pusher_thread.join(timeout=5.0)
                puller_thread.join(timeout=5.0)

        if worker_errors:
            print(f"[Avatar Stream Worker Error]: {worker_errors[0]}", file=sys.stderr)
            raise worker_errors[0]

        return " ".join(collected_sentences).strip()

    def _create_mic_icon(self, is_on: bool, size: int = 26) -> QIcon:
        """Draws the circular microphone icon matching the reference graphic:
        - Red circle (no slash) when clicked ON (is_on=True)
        - Grey circle (no slash) when clicked OFF (is_on=False)
        """
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Outer border ring & inner fill matching the two-tone badge style
        outer_color = QColor("#3d3d3d") if is_on else QColor("#c93b3b")
        inner_color = QColor("#555555") if is_on else QColor("#e05252")

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(outer_color)
        painter.drawEllipse(QRectF(1, 1, size - 2, size - 2))

        painter.setBrush(inner_color)
        painter.drawEllipse(QRectF(2.5, 2.5, size - 5, size - 5))

        # White microphone capsule
        painter.setBrush(QColor("#ffffff"))
        cap_w = size * 0.24
        cap_h = size * 0.36
        cap_x = (size - cap_w) / 2.0
        cap_y = size * 0.20
        painter.drawRoundedRect(
            QRectF(cap_x, cap_y, cap_w, cap_h), cap_w / 2.0, cap_w / 2.0
        )

        # White U-shaped cradle, vertical stem, and horizontal base
        pen = QPen(QColor("#ffffff"))
        pen.setWidthF(size * 0.065)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        arc_w = size * 0.40
        arc_h = size * 0.34
        arc_x = (size - arc_w) / 2.0
        arc_y = size * 0.33

        path = QPainterPath()
        path.moveTo(arc_x, arc_y + arc_h * 0.25)
        path.lineTo(arc_x, arc_y + arc_h * 0.5)
        path.arcTo(QRectF(arc_x, arc_y, arc_w, arc_h), 180, 180)
        path.lineTo(arc_x + arc_w, arc_y + arc_h * 0.25)
        painter.drawPath(path)

        center_x = size / 2.0
        stem_top = arc_y + arc_h
        stem_bot = size * 0.77
        painter.drawLine(
            int(round(center_x)),
            int(round(stem_top)),
            int(round(center_x)),
            int(round(stem_bot)),
        )

        base_w = size * 0.24
        painter.drawLine(
            int(round(center_x - base_w / 2.0)),
            int(round(stem_bot)),
            int(round(center_x + base_w / 2.0)),
            int(round(stem_bot)),
        )

        painter.end()
        return QIcon(pixmap)

    def _toggle_mute(self):
        status = not _audio.is_mic_muted()
        _audio.mute(status)
        self.mute_btn.setIcon(self._create_mic_icon(is_on=status))
        self.mute_btn.setToolTip("off" if status else "on")

    def load_data(self):
        if not os.path.exists(self.json_path):
            self.personality_data = {
                trait: 50 for trait in self.available_traits
            }
            self.save_data()
            return

        try:
            with open(self.json_path, "r") as f:
                content = f.read()
            self.json_data = json.loads(content)
            raw_traits = (
                self.json_data.get("personality", {})
                .get("adopt", {})
                .get("traits", {})
            )

            self.personality_data = {}
            for trait in self.available_traits:
                raw_val = raw_traits.get(trait, 50)
                try:
                    self.personality_data[trait] = int(float(raw_val))
                except (ValueError, TypeError):
                    self.personality_data[trait] = 50

            for trait, raw_val in raw_traits.items():
                if trait not in self.personality_data:
                    if trait not in self.available_traits:
                        self.available_traits.append(trait)
                    try:
                        self.personality_data[trait] = int(float(raw_val))
                    except (ValueError, TypeError):
                        self.personality_data[trait] = 50

        except Exception as e:
            raise e

    def save_data(self):
        if self.json_data is None:
            self.json_data = {"personality": {"adopt": {}}}
        if "personality" not in self.json_data:
            self.json_data["personality"] = {"adopt": {}}
        if "adopt" not in self.json_data["personality"]:
            self.json_data["personality"]["adopt"] = {}

        self.json_data["personality"]["adopt"]["traits"] = self.personality_data
        try:
            # Atomic: a turn that reads the persona mid-drag never sees a half-written file.
            target = os.path.realpath(self.json_path)
            tmp = f"{target}.tmp"
            with open(tmp, "w") as f:
                json.dump(self.json_data, f, indent=4)
            os.replace(tmp, target)
        except IOError as e:
            print(f"Failed to update file: {e}", file=sys.stderr)

    def add_trait(self, trait_name: str, default_val: int = 50):
        clean_trait = trait_name.strip().lower()
        if clean_trait and clean_trait not in self.personality_data:
            if clean_trait not in self.available_traits:
                self.available_traits.append(clean_trait)
            self.personality_data[clean_trait] = max(
                0, min(100, int(default_val))
            )
            self.save_data()
            self._build_trait_sliders()

    def _build_trait_sliders(self):
        """Constructs full-height studio mixing faders across the expanded EQ deck."""
        while self.sliders_layout.count():
            item = self.sliders_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                while item.layout().count():
                    sub_item = item.layout().takeAt(0)
                    if sub_item.widget():
                        sub_item.widget().deleteLater()

        self.slider_labels.clear()
        self.slider_widgets.clear()

        for trait, val in self.personality_data.items():
            col = QVBoxLayout()
            col.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.setSpacing(10)

            tag = QLabel(trait.upper()[:4])
            tag.setStyleSheet(
                "color: #00e5ff; font-size: 11px; font-weight: bold;"
                " letter-spacing: 1px;"
            )
            tag.setToolTip(f"Persona Trait: {trait.upper()}")
            col.addWidget(tag, alignment=Qt.AlignmentFlag.AlignCenter)

            # Extended fader height utilizing expanded panel space
            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(0, 100)
            slider.setValue(val)
            slider.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding
            )
            slider.setMinimumHeight(280)
            slider.valueChanged.connect(
                lambda v, t=trait: self._on_slider_changed(t, v)
            )
            col.addWidget(slider, alignment=Qt.AlignmentFlag.AlignCenter)

            val_lbl = QLabel(f"{val}%")
            val_lbl.setStyleSheet(
                "color: #ffffff; font-size: 11px; font-weight: bold;"
            )
            self.slider_labels[trait] = val_lbl
            self.slider_widgets[trait] = slider
            col.addWidget(val_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

            self.sliders_layout.addLayout(col)

    def init_ui(self):
        root = QWidget(self)
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(25, 20, 25, 20)
        main_layout.setSpacing(18)

        # =========================================================
        # 1. UPPER DECK: [ Left: Dialogue ] | [ Center: Avatar ] | [ Right: EQ Deck ]
        # =========================================================
        top_section = QHBoxLayout()
        top_section.setSpacing(18)

        # 1A. System Dialogue Stream (Upper-Left, 468px tall)
        chat_frame = QFrame()
        chat_frame.setProperty("class", "panel")
        chat_frame.setFixedHeight(468)
        c_layout = QVBoxLayout(chat_frame)
        c_layout.setContentsMargins(12, 10, 12, 12)

        c_title = QLabel("INFERENCE CONTEXT BUILDER // SYSTEM DIALOGUE STREAM")
        c_title.setProperty("class", "panel-title")
        c_layout.addWidget(c_title)

        self.chat_edit = QPlainTextEdit()
        self.chat_edit.setReadOnly(True)
        c_layout.addWidget(self.chat_edit)
        top_section.addWidget(chat_frame, 3)

        # 1B. LivePortrait Neural Avatar Viewport (Upper-Center, 468px tall)
        self.avatar_viewport = AvatarViewportWidget()
        self.avatar_viewport.setFixedHeight(468)
        self.avatar_viewport.setMinimumWidth(380)
        av_layout = QVBoxLayout(self.avatar_viewport)
        av_layout.setContentsMargins(12, 10, 12, 12)

        self.av_title = QLabel("NEURAL AVATAR FEED // LIVEPORTRAIT STREAM")
        self.av_title.setProperty("class", "panel-title")
        av_layout.addWidget(self.av_title)
        av_layout.addStretch()
        top_section.addWidget(self.avatar_viewport, 3)

        # 1C. Expanded Persona Traits EQ Console (Upper-Right, 468px tall)
        persona_frame = QFrame()
        persona_frame.setProperty("class", "panel")
        persona_frame.setFixedHeight(468)
        p_layout = QVBoxLayout(persona_frame)
        p_layout.setContentsMargins(12, 10, 12, 12)

        p_title = QLabel(
            "CORE PERSONA TRAIT EQUALIZATION MATRIX // MASTER CONSOLE"
        )
        p_title.setProperty("class", "panel-title")
        p_layout.addWidget(p_title)

        sliders_scroll = QScrollArea()
        sliders_scroll.setWidgetResizable(True)
        sliders_scroll.setStyleSheet("border: none; background: transparent;")
        sliders_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        sliders_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.sliders_container = QWidget()
        self.sliders_layout = QHBoxLayout(self.sliders_container)
        self.sliders_layout.setContentsMargins(20, 10, 20, 10)
        self.sliders_layout.setSpacing(24)
        self.sliders_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Populate fader strips
        self._build_trait_sliders()

        sliders_scroll.setWidget(self.sliders_container)
        p_layout.addWidget(sliders_scroll, 1)
        top_section.addWidget(persona_frame, 4)

        main_layout.addLayout(top_section)

        # =========================================================
        # 2. LOWER DECK: [ Left: Webcam ] | [ Right: Context Docs ]
        # =========================================================
        bot_section = QHBoxLayout()
        bot_section.setSpacing(18)

        # 2A. Webcam Viewport (Bottom-Left)
        self.webcam_viewport = WebcamWidget()
        w_layout = QVBoxLayout(self.webcam_viewport)
        w_layout.setContentsMargins(10, 8, 10, 10)

        w_header = QHBoxLayout()
        self.w_status_lbl = QLabel("LIVE WEBCAM FEED // VIEWPORT: OFF")
        self.w_status_lbl.setProperty("class", "panel-title")
        w_header.addWidget(self.w_status_lbl)
        w_header.addStretch()

        self.pause_btn = QPushButton("PAUSE")
        self.pause_btn.setVisible(False)
        self.pause_btn.clicked.connect(self._toggle_pause)
        w_header.addWidget(self.pause_btn)
        w_layout.addLayout(w_header)
        w_layout.addStretch()

        w_ctrls = QHBoxLayout()
        w_ctrls.setSpacing(8)
        self.cam_combo = QComboBox()
        self.cam_combo.addItem("SELECT CAM: OFF", -1)
        for name, idx in self.camera_list:
            self.cam_combo.addItem(f"{name[:14]} ({idx})", idx)
        self.cam_combo.currentIndexChanged.connect(
            self._on_cam_selection_changed
        )
        w_ctrls.addWidget(self.cam_combo)

        # Circular Mute Button placed immediately to the right of the camera dropdown
        self.mute_btn = QPushButton()
        self.mute_btn.setCheckable(True)
        self.mute_btn.setChecked(False)
        self.mute_btn.setFixedSize(28, 28)
        self.mute_btn.setIconSize(QSize(26, 26))
        self.mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute_btn.setToolTip("Mute: OFF (Click to mute)")
        self.mute_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0px; }"
            "QPushButton:hover { background: transparent; border: none; }"
        )
        self.mute_btn.setIcon(self._create_mic_icon(is_on=False))
        self.mute_btn.toggled.connect(self._toggle_mute)
        w_ctrls.addWidget(self.mute_btn)

        w_ctrls.addStretch()
        w_layout.addLayout(w_ctrls)
        bot_section.addWidget(self.webcam_viewport, 1)

        # 2B. Context Documents Target (Bottom-Right)
        self.docs_pane = DropAreaWidget()
        d_layout = QVBoxLayout(self.docs_pane)
        d_layout.setContentsMargins(10, 8, 10, 10)

        d_title = QLabel("CONTEXT DOCS ARCHIVE RESOURCE TARGET")
        d_title.setProperty("class", "panel-title")
        d_layout.addWidget(d_title)

        self.docs_scroll = QScrollArea()
        self.docs_scroll.setWidgetResizable(True)
        self.docs_scroll.setStyleSheet("border: none; background: transparent;")

        self.docs_container = QWidget()
        self.docs_container_layout = QVBoxLayout(self.docs_container)
        self.docs_container_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.docs_container_layout.setSpacing(6)

        self.empty_msg = QLabel("DRAG & DROP REFERENCE FILES HERE")
        self.empty_msg.setStyleSheet("color: #444444; font-size: 11px;")
        self.empty_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.docs_container_layout.addWidget(self.empty_msg)

        self.docs_scroll.setWidget(self.docs_container)
        d_layout.addWidget(self.docs_scroll)
        self.docs_pane.files_dropped.connect(self._on_files_dropped)

        bot_section.addWidget(self.docs_pane, 1)
        main_layout.addLayout(bot_section)

        def update_microphone_state():
            while self.window_is_open:
                self.mute_btn.setIcon(self._create_mic_icon(is_on=_audio.is_mic_muted()))
                self.mute_btn.setToolTip("off" if _audio.is_mic_muted() else "on")
                time.sleep(1.5)

        self.monitor_microphone: threading.Thread = threading.Thread(target=update_microphone_state, daemon=True)
        self.monitor_microphone.start()

    def _on_slider_changed(self, trait: str, val: int):
        self.personality_data[trait] = val
        if trait in self.slider_labels:
            self.slider_labels[trait].setText(f"{val}%")
        self.save_data()  # the next turn compares the file with what the broker has, and sends the change first

    def _on_text_received(self, text: str):
        self.chat_edit.appendPlainText(text)
        self.chat_edit.moveCursor(QTextCursor.MoveOperation.End)

    def update_text(self, name: str, text: str):
        self.sig_update_text.emit(f"{name}: {text}\n")

    def clear_text(self):
        self.chat_edit.clear()

    def get_contents(self) -> list:
        return list(self.dropped_files)

    def clear_documents(self):
        removed = list(self.dropped_files)
        self.dropped_files.clear()
        self._refresh_doc_list()
        self._forget_documents(removed)

    def _on_files_dropped(self, paths: list):
        for p in paths:
            norm = os.path.abspath(p)
            if norm not in self.dropped_files:
                self.dropped_files.append(norm)
                global do_inference

                mime_type, encoding = mimetypes.guess_type(norm)

                if do_inference:

                    def obj_inference(_path, mime_type=mime_type):
                        name = os.path.basename(_path)

                        def react(kind=""):
                            line = self.drop_lines.pick(name, os.path.getsize(_path), args.user_name,
                                                        self.personality_data.get("aggression", 0), kind)
                            if line:
                                self.update_text(args.voice, line)
                                threading.Thread(target=self._speak_line, args=(line,), daemon=True).start()
                            return line

                        try:
                            mime_type = mime_type or sniff(_path)
                            if mime_type and "image" in mime_type:
                                reacted = react()          # at once; what is in it is kept for when it is asked about
                                input_image = Image.open(_path)
                                input_image.thumbnail(
                                    (512, 512), Image.Resampling.LANCZOS
                                )
                                image_type = input_image.format
                                if image_type not in ("JPEG", "PNG", "WEBP"):
                                    image_type = "PNG"

                                buffer = BytesIO()
                                input_image.save(buffer, format=image_type)
                                out = conversation.image(
                                    buffer.getvalue(),
                                    "Describe the photo you see in detail.",
                                    args.user_name,
                                    {"max_new_tokens": 512, "temperature": 0.25},
                                )
                                if not reacted:
                                    self.update_text(args.voice, out["entry"]["text"])

                            else:
                                text = (extract_pdf_text(_path) if mime_type and "pdf" in mime_type
                                        else read_text_file(_path))
                                if not (text or "").strip():
                                    react("unreadable")
                                    self.update_text("system", f"{name}: no readable text; send a text file, PDF, Word file or image.")
                                    return
                                reacted = react()
                                out = conversation.document(
                                    name,
                                    text,
                                    args.user_name,
                                    {"summarize": True, "max_new_tokens": 250},
                                )
                                if out["accepted"]:
                                    if not reacted:
                                        self.update_text(args.voice, out["entry"]["text"])
                                else:
                                    note = out.get("message") or f"{name} was not accepted."
                                    if out.get("remembered") and react("big"):
                                        print(f"[document] {note}", flush=True)     # routine: not on the screen
                                    else:
                                        self.update_text("system", note)
                        except Exception as e:
                            self.report_error(name, e)

                    threading.Thread(
                        target=obj_inference, args=(norm,), daemon=True
                    ).start()

        self._refresh_doc_list()

    def _refresh_doc_list(self):
        for i in reversed(range(self.docs_container_layout.count())):
            item = self.docs_container_layout.itemAt(i)
            widget = item.widget() if item else None
            if widget and widget != self.empty_msg:
                self.docs_container_layout.removeWidget(widget)
                widget.deleteLater()

        if not self.dropped_files:
            self.empty_msg.setVisible(True)
        else:
            self.empty_msg.setVisible(False)
            for filepath in self.dropped_files:
                row = QFrame()
                row.setStyleSheet(
                    "background-color: #080808; border: 1px solid #1a1a1a;"
                    " padding: 4px;"
                )
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(8, 2, 8, 2)

                fname = os.path.basename(filepath)
                lbl = QLabel(f">> {fname.upper()}")
                lbl.setStyleSheet("color: #cccccc; font-size: 11px;")
                row_layout.addWidget(lbl)
                row_layout.addStretch()

                del_btn = QPushButton("X")
                del_btn.setFixedSize(22, 22)
                del_btn.setStyleSheet(
                    "background-color: #260c0c; color: #ff5555; border: 1px"
                    " solid #441111;"
                )
                del_btn.clicked.connect(
                    lambda _, fp=filepath: self._remove_doc(fp)
                )
                row_layout.addWidget(del_btn)

                self.docs_container_layout.addWidget(row)

    def _remove_doc(self, filepath: str):
        if filepath in self.dropped_files:
            self.dropped_files.remove(filepath)
            self._refresh_doc_list()
            self._forget_documents([filepath])

    def _forget_documents(self, paths: list) -> None:
        """Documents live in the broker's Context Bank; removing one here takes it out of there too."""
        names = [os.path.basename(p) for p in paths if not (mimetypes.guess_type(p)[0] or "").startswith("image")]
        if not (do_inference and names):
            return

        def work():
            try:
                with Pyro5.api.Proxy(self.pyro_host) as proxy:
                    for name in names:
                        proxy.remove_from_context_bank(name)
            except Exception as e:
                self.report_error("remove document", e)

        threading.Thread(target=work, daemon=True).start()

    def build_mjpeg(self, frame: bytes, duration: float = 5.0) -> bytes | None:
        now = time.time()

        if (
                not hasattr(self, "_mjpeg_batch_start")
                or self._mjpeg_batch_start is None
        ):
            self._mjpeg_batch_start = now

        self.motion_jpeg_buffer.append(frame)

        elapsed = now - self._mjpeg_batch_start
        if elapsed < duration:
            return None

        mjpeg_data = b"".join(self.motion_jpeg_buffer)
        self.motion_jpeg_buffer.clear()
        self._mjpeg_batch_start = now

        return mjpeg_data

    def periodic_task(self, stop_event, interval_seconds, frame_bytes):
        while not stop_event.is_set():
            print(f"Task executed at {time.strftime('%X')}")
            with Pyro5.api.Proxy(self.pyro_host) as proxy:
                print("image inferencing", self.pyro_host)
                model_output = proxy.image_inference(
                    prompt="Describe the photo you see in detail.",
                    motion_jpeg=frame_bytes,
                    max_frames=30,
                )
                print(model_output)
            stop_event.wait(timeout=interval_seconds)

    def _camera_stream_worker(self, device_index: int):
        try:
            generator = stream(device_index)
            for frame_bytes in generator:
                if self.stream_active_index != device_index:
                    break
                if not self.stream_paused:
                    frame_bytes = id_service.label_img_bytes(frame_bytes)
                    self.sig_camera_frame.emit(frame_bytes)

                    global do_inference

                    if do_inference and not turn_lock.locked():
                        mjpeg = self.build_mjpeg(
                            frame=frame_bytes, duration=5.0
                        )
                        if mjpeg is not None:

                            def mjpeg_inference(mjpeg):
                                # One clip at a time: the broker drops extra ones, so don't send them.
                                if not self.video_inflight.acquire(blocking=False):
                                    return
                                try:
                                    out = conversation.video(
                                        mjpeg, id_service.take_present(), {"max_frames": 30}
                                    )
                                    entry = out.get("entry")
                                    print("camera:", entry["text"] if entry else "no change")
                                except Exception as e:
                                    print(f"[camera] {type(e).__name__}: {e}", file=sys.stderr)
                                finally:
                                    self.video_inflight.release()

                            threading.Thread(
                                target=mjpeg_inference,
                                args=(mjpeg,),
                                daemon=True,
                            ).start()

                time.sleep(0.5)
        except Exception as e:
            print(f"Webcam worker error: {e}", file=sys.stderr)

    def _on_cam_selection_changed(self, index: int):
        dev_idx = self.cam_combo.currentData()
        self.stream_active_index = dev_idx
        self.stream_paused = False

        if dev_idx == -1:
            self.webcam_viewport.set_off(True)
            self.pause_btn.setVisible(False)
            self.w_status_lbl.setText("LIVE WEBCAM FEED // VIEWPORT: OFF")
            self.active_stream = None
        else:
            self.webcam_viewport.set_off(False)
            self.pause_btn.setVisible(True)
            self.pause_btn.setText("PAUSE")
            self.w_status_lbl.setText(
                f"LIVE WEBCAM FEED // DEV {dev_idx}: ACTIVE"
            )
            t = threading.Thread(
                target=self._camera_stream_worker, args=(dev_idx,), daemon=True
            )
            self.active_stream = t
            t.start()

    def _toggle_pause(self):
        self.stream_paused = not self.stream_paused
        self.webcam_viewport.set_paused(self.stream_paused)
        self.pause_btn.setText("RESUME" if self.stream_paused else "PAUSE")

    def play_audio(self, audio_arr: np.ndarray, sample_rate: int):
        def _playback_pipeline():
            try:
                data_float = (
                    audio_arr.astype(np.float32)
                    if audio_arr.dtype != np.float32
                    else audio_arr
                )
                block_size = 256
                total_frames = len(data_float)

                with sd.OutputStream(
                        samplerate=sample_rate,
                        channels=1,
                        blocksize=block_size,
                        dtype="float32",
                ) as stream_out:
                    for start_idx in range(0, total_frames, block_size):
                        end_idx = min(start_idx + block_size, total_frames)
                        chunk = data_float[start_idx:end_idx]
                        if len(chunk) == 0:
                            break
                        if len(chunk) < block_size:
                            padded = np.zeros(block_size, dtype=np.float32)
                            padded[: len(chunk)] = chunk
                            chunk = padded

                        stream_out.write(chunk)
                        self.sig_audio_chunk.emit(chunk)

                self.sig_audio_chunk.emit(
                    np.zeros(block_size, dtype=np.float32)
                )
            except Exception as ex:
                print(f"[Audio Error]: {ex}", file=sys.stderr)

        try:
            play = threading.Thread(target=_playback_pipeline, daemon=True)
            play.start()
            play.join()
        except RuntimeError as e:
            print(e)

    def play_audio_tensor(self, audio_tensor: torch.Tensor, sample_rate: int):
        try:
            arr = audio_tensor.detach().cpu().numpy().flatten()
            self.play_audio(arr, sample_rate)
        except Exception as ex:
            print(f"[Audio Tensor Error]: {ex}", file=sys.stderr)

    def _handle_ctrl_c_shortcut(self) -> None:
        """Handles Ctrl+C when the Qt GUI window is focused.
        Copies text if the user has an active selection in chat_edit,
        otherwise triggers application shutdown.
        """
        if self.chat_edit.textCursor().hasSelection():
            self.chat_edit.copy()
        else:
            self.shutdown("GUI Ctrl+C shortcut")

    def shutdown(self, reason: str = "Shutdown requested") -> None:
        """Cleanly terminates all camera workers, audio streams,
        and guarantees all background threads exit without hanging.
        """
        self.window_is_open = False
        print(f"\n[SHUTDOWN] {reason}. Terminating all threads...")

        self.stream_active_index = -1
        self.stream_paused = True

        if hasattr(self, "transcriber") and hasattr(self.transcriber, "stop"):
            try:
                self.transcriber.stop()
            except Exception:
                pass

        os._exit(0)

    def closeEvent(self, event: QCloseEvent) -> None:
        event.accept()
        self.shutdown("Window close triggered")

    def _say(self, reply) -> None:
        """Speaks a reply, sentence by sentence on the screen as each begins to sound. With barge-in the microphone
        stays open, and the broker learns what was spoken if the reply is interrupted."""
        def on_sentence(sentence: str) -> None:
            filter_system.register_tts_output(sentence)
            self.update_text(args.voice, sentence)

        speak = self.barge.speak if self.barge else self.player.say
        speak(reply, args.voice, on_sentence, self.sig_audio_chunk.emit)
        if self.player.was_stopped:
            print("[interrupted]", flush=True)

    def _speak_line(self, line: str) -> None:
        """Speaks a line of v6's own (a dropped file), after any reply in progress. Not _say: talking over it stops
        it, but the broker must not be told to cut its latest reply."""
        spoken = line.replace("*", "").strip()
        with turn_lock:
            mute = not (self.barge and self.barge.enabled) and not _audio.is_mic_muted()
            try:
                if mute:
                    _audio.mute(True)
                filter_system.register_tts_output(spoken)
                self.player.say(lambda: [spoken], args.voice, None, self.sig_audio_chunk.emit)
            except Exception as e:
                self.report_error("voice", e)
            finally:
                if mute:
                    _audio.mute(False)

    def process(self, user_input: str, audio_data: AudioData) -> None:
        if args.no_inference:
            pass
        else:
            global do_inference
            user_input = user_input.lower().strip()
            if not user_input:
                return
            # While a reply is spoken, its own echo is not an interruption; anything else is.
            echo = filter_system.should_discard_stt(user_input)
            if self.barge and not echo and self.barge.heard(user_input):
                self.update_text(args.user_name, user_input)        # "stop": quiet, and nothing to answer
                return
            with turn_lock:
                open_mic = bool(self.barge and self.barge.enabled)
                if not open_mic:
                    _audio.mute(True)
                muted_on_purpose = False
                try:
                    if len(user_input) > 0:
                        if remove_punctuations(user_input).lower().strip() == "exit":
                            self.shutdown("Voice command 'exit'")

                        if "erase chat history" in remove_punctuations(user_input):
                            conversation.clear()
                            return

                        if "pause listening" in remove_punctuations(user_input):
                            _audio.mute(True)
                            muted_on_purpose = True
                            return

                        if not echo:
                            self.update_text(args.user_name, user_input)

                            if do_inference:
                                # Only the new input goes out: the broker has the history, and gets any
                                # persona or trait change from the file before it answers.
                                def reply():
                                    return conversation.sentences(
                                        user_input,
                                        args.user_name,
                                        {
                                            "modality": "speech",
                                            "heard_by": "whisper-tiny.en",   # SentenceIsolatedTranscriber's model below
                                            "temperature": args.temperature,
                                            **({"max_new_tokens": args.max_output_tokens}
                                               if args.max_output_tokens > 0 else {}),
                                        },
                                    )

                                if face_enabled:
                                    clear_console()
                                    print("FACE ENABLED")
                                    self.stream_sentences_to_avatar(
                                        sentences=reply,
                                        voice=args.voice,
                                        prebuffer_seconds=args.prebuffer_seconds,
                                    )
                                else:
                                    self._say(reply)

                        else:
                            print(in_red(f"[system echo <<{user_input}>> is ignored]."))
                except Exception as e:
                    self.report_error("reply", e)
                    raise e
                finally:
                    if not open_mic and not muted_on_purpose:
                        _audio.mute(False)


def use_barge_in() -> bool:
    """-bi on/off, or (auto) whether the default microphone and speaker are one echo-cancelling USB device."""
    if args.barge_in != "auto":
        return args.barge_in == "on"
    try:
        import pulsectl
        with pulsectl.Pulse("v6-barge-in") as pulse:
            info = pulse.server_info()
            return cancels_its_own_echo(info.default_source_name, info.default_sink_name)
    except Exception as e:
        print(f"barge-in: devices unknown ({type(e).__name__}: {e})", file=sys.stderr)
        return False


# Register with TranscriptionEndpoint to eliminate metaclass conflicts
try:
    TranscriptionEndpoint.register(UIModelClient)
except Exception:
    pass

# ---------------------------------------------------------
# Orchestration Execution Context (Native Wayland Loop)
# ---------------------------------------------------------
if __name__ == "__main__":
    qt_app = QApplication(sys.argv)

    _app = UIModelClient(args.instruction_path, args.pyro_host)
    _app.show()

    # Handle terminal Ctrl+C (SIGINT)
    signal.signal(
        signal.SIGINT,
        lambda sig, frame: _app.shutdown("Ctrl+C (SIGINT) received"),
    )

    # Wake Python interpreter periodically so Qt's C++ event loop yields to SIGINT
    sigint_timer = QTimer()
    sigint_timer.start(200)
    sigint_timer.timeout.connect(lambda: None)

    # With barge-in the microphone is open all the time and hears you over the voice in pieces: a lower threshold,
    # the moment before the first word, and every block to the detector. The wait after your last word: 1.2 s.
    transcriber = SentenceIsolatedTranscriber(
        model_name="tiny.en", endpoint=_app, silence_duration_sec=1.2, preroll_sec=0.6,
        **({"silence_threshold": 0.008, "on_block": _app.barge.feed} if _app.barge else {}),
    )
    _app.transcriber = transcriber

    transcriber_thread = threading.Thread(target=transcriber.start, daemon=True)
    transcriber_thread.start()

    sys.exit(qt_app.exec())
