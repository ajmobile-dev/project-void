"""Animation and voice for the Meshy model in Column 3 of vulkan_window.py.

VoiceClip   decodes a voice source: a WAV file path, WAV bytes, or raw PCM bytes.
VoicePlayer plays a clip through QtMultimedia and reports the playback clock.
Captions   word timings for on-screen captions: from given text (aligned to the voice's loudness)
            or from a local faster-whisper transcription (real word timestamps).
MeshyAnimator produces one pose per frame: idle head sway, random blinks, mouse-drag rotation,
            and jawOpen driven by the voice loudness. set_jaw()/set_blink() let other code
            (for example TTS lip-sync) override the face directly.
"""

import math
import os
import random
import re
import struct
import sys
import threading
import time

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QElapsedTimer, QIODevice
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

ENVELOPE_HOP_S = 0.010          # loudness envelope resolution
WHISPER_MODEL = "base.en"       # faster-whisper model used when no text is given
LIPSYNC_OFFSET_MS = 0           # + shifts the mouth later, - earlier, relative to the audio clock (7.7)
JAW_CAP = 0.55                  # conversational jawOpen cap (bug-fixes.md 6A.2)


def _log(msg: str) -> None:
    print(f"[voice] {msg}", file=sys.stderr, flush=True)


# ------------------------------------------------------------------------------------- voice

class VoiceClip:
    """Decoded audio: int16 PCM for playback plus a 0..1 jaw curve sampled every 10 ms."""

    def __init__(self, samples: np.ndarray, sample_rate: int, origin: str) -> None:
        # samples: float32 in [-1, 1], shape (frames, channels)
        self.sample_rate = int(sample_rate)
        self.channels = samples.shape[1]
        self.origin = origin
        self.duration = samples.shape[0] / self.sample_rate
        self.pcm16 = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

        mono = samples.mean(axis=1)
        self.mono = mono.astype(np.float32)
        hop = max(1, int(self.sample_rate * ENVELOPE_HOP_S))
        frames = len(mono) // hop
        rms = np.sqrt((mono[: frames * hop].reshape(frames, hop) ** 2).mean(axis=1)) if frames else np.zeros(1)
        self.rms, self.hop_s = rms.astype(np.float32), ENVELOPE_HOP_S
        # Fallback when there is no phoneme timeline: floor = max(20th percentile, -50 dBFS),
        # 0.65-gamma compression, capped at the conversational jawOpen limit (4.2, 7.5).
        floor = max(float(np.percentile(rms, 20)), 10 ** (-50 / 20))
        ceil = max(float(np.percentile(rms, 95)), floor * 1.5)
        self.jaw_curve = np.clip((np.maximum(rms - floor, 0.0) / (ceil - floor)), 0.0, 1.0) ** 0.65 * JAW_CAP

    @classmethod
    def from_source(cls, source, sample_rate: int = 24000, channels: int = 1, sample_width: int = 2):
        """source: path (str / PathLike) to a WAV file, WAV bytes, or raw PCM bytes.

        Raw PCM (bytes without a RIFF/WAVE header) is read as little-endian signed integers with the
        given sample_rate, channels and sample_width (bytes per sample: 1 unsigned, 2, 3 or 4 signed).
        """
        if isinstance(source, (str, os.PathLike)):
            with open(source, "rb") as fh:
                data, origin = fh.read(), f"file {os.fspath(source)}"
        elif isinstance(source, (bytes, bytearray, memoryview)):
            data, origin = bytes(source), f"bytes ({len(source)} B)"
        else:
            raise TypeError(f"voice source must be a path or bytes, not {type(source).__name__}")

        if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            fmt_code, channels, sample_rate, bits, pcm = cls._parse_wav(data)
            origin += ", WAV"
        else:
            fmt_code, bits, pcm = 1, sample_width * 8, data
            origin += ", raw PCM"
        return cls(cls._to_float(pcm, fmt_code, bits, channels), sample_rate, origin)

    @staticmethod
    def _parse_wav(data: bytes):
        pos, fmt, pcm = 12, None, None
        while pos + 8 <= len(data):
            cid, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
            body = data[pos + 8:pos + 8 + size]
            if cid == b"fmt ":
                code, ch, rate, _, _, bits = struct.unpack_from("<HHIIHH", body, 0)
                if code == 0xFFFE and len(body) >= 26:          # WAVE_FORMAT_EXTENSIBLE
                    code = struct.unpack_from("<H", body, 24)[0]
                fmt = (code, ch, rate, bits)
            elif cid == b"data":
                pcm = body
            pos += 8 + size + (size & 1)
        if fmt is None or pcm is None:
            raise ValueError("WAV data has no fmt or data chunk")
        return fmt[0], fmt[1], fmt[2], fmt[3], pcm

    @staticmethod
    def _to_float(pcm: bytes, code: int, bits: int, channels: int) -> np.ndarray:
        width = bits // 8
        usable = len(pcm) - len(pcm) % (width * channels)
        pcm = pcm[:usable]
        if code == 3 and bits == 32:
            x = np.frombuffer(pcm, "<f4").astype(np.float32)
        elif code == 3 and bits == 64:
            x = np.frombuffer(pcm, "<f8").astype(np.float32)
        elif code == 1 and bits == 8:
            x = (np.frombuffer(pcm, np.uint8).astype(np.float32) - 128.0) / 128.0
        elif code == 1 and bits == 16:
            x = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768.0
        elif code == 1 and bits == 24:
            b = np.frombuffer(pcm, np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            x = (np.where(v & 0x800000, v - 0x1000000, v)).astype(np.float32) / 8388608.0
        elif code == 1 and bits == 32:
            x = np.frombuffer(pcm, "<i4").astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"unsupported WAV encoding: format {code}, {bits} bits")
        return x.reshape(-1, channels)

    def jaw_at(self, t: float) -> float:
        i = int(t / ENVELOPE_HOP_S)
        return float(self.jaw_curve[i]) if 0 <= i < len(self.jaw_curve) else 0.0


class VoicePlayer:
    """Plays a VoiceClip on the default output; the clock keeps running even without audio output."""

    def __init__(self, clip: VoiceClip, parent=None) -> None:
        self.clip = clip
        self.sink = None
        self.audio_ok = False
        self._clock = QElapsedTimer()
        fmt = QAudioFormat()
        fmt.setSampleRate(clip.sample_rate)
        fmt.setChannelCount(clip.channels)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull() or not device.isFormatSupported(fmt):
            _log(f"WARNING: no output device for {clip.sample_rate} Hz x{clip.channels}; animating without sound")
        else:
            self._bytes = QByteArray(clip.pcm16)
            self._buffer = QBuffer(self._bytes, parent)
            self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            self.sink = QAudioSink(device, fmt, parent)
            self.device_name = device.description()

    def start(self) -> None:
        if self.sink is not None:
            self.sink.start(self._buffer)
            # Compare by name: Qt 6.12 moved QAudio.Error to QtAudio.Error, so enum identity differs.
            err, state = self.sink.error(), self.sink.state()
            self.audio_ok = getattr(err, "name", str(err)).endswith("NoError")
            self.audio_state = getattr(state, "name", str(state))
            if not self.audio_ok:
                _log(f"WARNING: audio output error {err}; animating without sound")
        self._clock.start()

    @property
    def elapsed(self) -> float:
        """Playback position in seconds. With a sink: samples handed to the device minus the device
        buffer (what is actually audible), else the wall-clock timer; plus LIPSYNC_OFFSET_MS (7.7)."""
        if not self._clock.isValid():
            return 0.0
        t = self._clock.elapsed() / 1000.0
        if self.sink is not None and self.audio_ok:
            bytes_per_s = self.clip.sample_rate * self.clip.channels * 2
            played = self.sink.processedUSecs() / 1e6 - self.sink.bufferSize() / bytes_per_s
            if played > 0.0 or self.sink.processedUSecs() > 0:
                t = max(0.0, played)
        t -= LIPSYNC_OFFSET_MS / 1000.0
        self._last_elapsed = max(getattr(self, "_last_elapsed", 0.0), t)     # never runs backwards
        return self._last_elapsed

    @property
    def finished(self) -> bool:
        # Wall clock, not the audio clock: the audio clock stops one device buffer short of the end.
        if not self._clock.isValid():
            return False
        wall = self._clock.elapsed() / 1000.0
        if self.sink is not None and self.audio_ok and wall > self.clip.duration * 0.5:
            if getattr(self.sink.state(), "name", "").startswith("Idle"):
                return True
        return wall >= self.clip.duration + 0.4

    @property
    def latency_s(self) -> float:
        """Device buffer subtracted by the audio clock (0 without a sink)."""
        if self.sink is None or not self.audio_ok:
            return 0.0
        return self.sink.bufferSize() / (self.clip.sample_rate * self.clip.channels * 2)

    def stop(self) -> None:
        if self.sink is not None:
            self.sink.stop()


# ---------------------------------------------------------------------------------- captions

class Captions:
    """Words with start/end times (seconds from the start of the clip)."""

    def __init__(self, words, source: str) -> None:
        self.words = [(float(a), float(b), str(w).strip()) for a, b, w in words if str(w).strip()]
        self.source = source

    @property
    def text(self) -> str:
        return " ".join(w for _, _, w in self.words)

    def index_at(self, t: float) -> int:
        """Index of the word being spoken at time t (the last word started), or -1 before the first."""
        idx = -1
        for i, (start, _, _) in enumerate(self.words):
            if start <= t:
                idx = i
            else:
                break
        return idx

    @classmethod
    def from_text(cls, text: str, clip: VoiceClip) -> "Captions":
        """Spread the words over the voiced parts of the clip, in proportion to their length.

        Pauses in the voice get no words, so words land on speech. Timing is approximate."""
        words = text.split()
        if not words:
            return cls([], "text")
        voiced = clip.jaw_curve > 0.05
        gap = int(0.12 / ENVELOPE_HOP_S)                    # bridge short dips inside words
        idx = np.flatnonzero(voiced)
        if len(idx):
            for a, b in zip(idx[:-1], idx[1:]):
                if 1 < b - a <= gap:
                    voiced[a:b] = True
        frames = np.flatnonzero(voiced)
        weights = np.array([max(2, len(re.sub(r"\W", "", w))) for w in words], dtype=np.float64)
        frac = np.concatenate([[0.0], np.cumsum(weights)]) / weights.sum()   # text position before word i
        if not len(frames):
            return cls([(frac[i] * clip.duration, frac[i + 1] * clip.duration, w) for i, w in enumerate(words)], "text")

        # Anchor punctuation to pauses: each pause (>= 0.25 s) in the voice is matched to the phrase
        # boundary whose text position is closest to the voiced time spoken so far.
        k_of_pause = [k for k in range(1, len(frames)) if frames[k] - frames[k - 1] >= 25]
        boundaries = [i + 1 for i, w in enumerate(words[:-1]) if re.search(r"[.,?!;:]$", w)]
        anchors, last = [(0.0, 0.0)], 0
        for k in k_of_pause:
            v = k / len(frames)
            cands = [b for b in boundaries if b > last]
            if not cands:
                break
            b = min(cands, key=lambda b: abs(frac[b] - v) - (0.03 if re.search(r"[.?!]$", words[b - 1]) else 0.0))
            if abs(frac[b] - v) < 0.15:
                anchors.append((frac[b], float(k)))
                last = b
        anchors.append((1.0, float(len(frames))))
        ax, ak = np.array([a[0] for a in anchors]), np.array([a[1] for a in anchors])

        def time_at(f, end=False):
            k = float(np.interp(f, ax, ak))
            k = min(len(frames) - 1, max(0, int(math.ceil(k) - 1 if end else math.floor(k))))
            return frames[k] * ENVELOPE_HOP_S + (ENVELOPE_HOP_S if end else 0.0)

        out = [(time_at(frac[i]), time_at(frac[i + 1], end=True), w) for i, w in enumerate(words)]
        return cls(out, "text")

    _model = None
    _model_lock = threading.Lock()

    @classmethod
    def whisper_available(cls) -> bool:
        try:
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    @classmethod
    def from_whisper(cls, clip: VoiceClip) -> "Captions":
        """Transcribe with faster-whisper (CPU, int8). Safe to call from a worker thread."""
        from faster_whisper import WhisperModel
        with cls._model_lock:
            if cls._model is None:
                cls._model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
            model = cls._model
            n16 = int(len(clip.mono) * 16000 / clip.sample_rate)
            audio = np.interp(np.linspace(0, len(clip.mono) - 1, n16), np.arange(len(clip.mono)), clip.mono).astype(np.float32)
            segments, _ = model.transcribe(audio, language="en", word_timestamps=True, beam_size=1)
            words = [(w.start, w.end, w.word) for seg in segments for w in (seg.words or [])]
        return cls(words, f"whisper {WHISPER_MODEL}")


    @classmethod
    def from_text_and_whisper(cls, text: str, clip: VoiceClip) -> "Captions":
        """Show the given text, timed by Whisper: matching words take Whisper's times, the rest are
        interpolated between their matched neighbours (so the words shown are exactly `text`)."""
        import difflib
        heard = cls.from_whisper(clip).words
        words = text.split()
        if not heard or not words:
            return cls.from_text(text, clip)

        def norm(w):
            return re.sub(r"[^a-z0-9']", "", w.lower())

        times = [None] * len(words)
        matcher = difflib.SequenceMatcher(a=[norm(w) for w in words], b=[norm(h[2]) for h in heard], autojunk=False)
        for block in matcher.get_matching_blocks():
            for k in range(block.size):
                times[block.a + k] = heard[block.b + k][:2]
        # Interpolate unmatched runs between the matched words around them.
        i = 0
        while i < len(words):
            if times[i] is not None:
                i += 1
                continue
            j = i
            while j < len(words) and times[j] is None:
                j += 1
            lo = times[i - 1][1] if i > 0 else 0.0
            hi = times[j][0] if j < len(words) else clip.duration
            span = max(0.05, hi - lo) / (j - i)
            for k in range(i, j):
                times[k] = (lo + (k - i) * span, lo + (k - i + 1) * span)
            i = j
        return cls([(a, b, w) for (a, b), w in zip(times, words)], f"text timed by whisper {WHISPER_MODEL}")


class CaptionJob:
    """Runs Whisper on a worker thread; poll .done, then read .captions / .error.
    With text, the text is shown and Whisper only supplies the timing."""

    def __init__(self, clip: VoiceClip, text: str = None) -> None:
        self.captions, self.error, self.done = None, None, False
        self.started = time.monotonic()
        threading.Thread(target=self._run, args=(clip, text), daemon=True).start()

    def _run(self, clip, text):
        try:
            self.captions = Captions.from_text_and_whisper(text, clip) if text else Captions.from_whisper(clip)
            try:                                   # warm the espeak-ng IPA cache off the GUI thread
                from .meshy_visemes import build_timeline
                build_timeline(self.captions.words)
            except Exception as exc:
                _log(f"WARNING: phoneme timeline unavailable: {exc!r}")
        except Exception as exc:
            self.error = exc
        self.seconds = time.monotonic() - self.started
        self.done = True


# --------------------------------------------------------------------------------- animation

class MeshyAnimator:
    """Builds the per-frame pose dict consumed by MeshyModelRenderer.render()."""

    NECK_SHARE = 0.4                       # Neck takes 40% of head rotation, Head 60%

    def __init__(self) -> None:
        self._t0 = time.monotonic()
        self._last = self._t0
        self.voice = None                  # VoicePlayer while speaking (optionally .solver)
        self.close = 0.0
        self.nod = 0.0
        self.mouth = {}                    # speech lip shapes from the solver (Phase B recipes)
        self.bangs, self.bangs_vel = 0.0, 0.0   # hairBangsSway spring state
        self._prev_turn = None
        self.base_emote = {}               # Rule 3 baseline emotion weights (set_emote)
        self.jaw = 0.0
        self.blink = 0.0
        self._blink_start = None
        self._next_blink = self._t0 + random.uniform(1.0, 2.5)
        self.yaw = self.pitch = 0.0        # model rotation from mouse drag (radians)
        self._jaw_override = None
        self._blink_override = None

    # hooks for other code (e.g. TTS lip-sync)
    def set_jaw(self, value) -> None:
        """Force jawOpen to value (0..1); None returns control to the voice/idle animation."""
        self._jaw_override = None if value is None else float(np.clip(value, 0.0, 1.0))

    def set_emote(self, weights: dict) -> None:
        """Baseline emotion as ARKit weights, e.g. {"mouthSmileLeft": 0.3, "mouthSmileRight": 0.3}.
        Upper face passes through; lower face is attenuated by the active viseme's lock (Rule 3)."""
        self.base_emote = {k: float(np.clip(v, 0.0, 1.0)) for k, v in (weights or {}).items()}

    def set_blink(self, value) -> None:
        """Force both eyelid shutters to value (0..1); None returns to automatic blinking."""
        self._blink_override = None if value is None else float(np.clip(value, 0.0, 1.0))

    def drag(self, dx_px: float, dy_px: float) -> None:
        self.yaw += dx_px * 0.01
        self.pitch = float(np.clip(self.pitch + dy_px * 0.005, -0.5, 0.5))

    def _blink_value(self, now: float) -> float:
        if self._blink_start is None and now >= self._next_blink:
            self._blink_start = now
        if self._blink_start is None:
            return 0.0
        t = now - self._blink_start
        close, hold, open_ = 0.05, 0.03, 0.07                  # 150 ms blink (7.8)
        if t < close:
            return t / close
        if t < close + hold:
            return 1.0
        if t < close + hold + open_:
            return 1.0 - (t - close - hold) / open_
        self._blink_start = None
        self._next_blink = now + random.uniform(2.5, 4.5)
        return 0.0

    def pose(self) -> dict:
        now = time.monotonic()
        dt = min(0.1, now - self._last)
        self._last = now
        t = now - self._t0

        stress = 0.0
        solver = getattr(self.voice, "solver", None) if self.voice is not None else None
        if solver is not None and self._jaw_override is None:
            # Phoneme timeline (meshy_visemes): MBP seals, silence gate, filter and clamp happen there.
            at = self.voice.elapsed
            w = solver.weights(at, dt)
            self.jaw, self.close = w.pop("jawOpen"), w.pop("mouthClose")
            self.mouth = w
            lock = solver.lock
            stress = solver.stress_pulse(at)
        else:
            target_jaw = 0.0
            if self.voice is not None:
                target_jaw = self.voice.clip.jaw_at(self.voice.elapsed)
            if self._jaw_override is not None:
                target_jaw = self._jaw_override
            tau = 0.025 if target_jaw > self.jaw else 0.060           # exp() filter (7.3)
            self.jaw += (target_jaw - self.jaw) * (1.0 - math.exp(-dt / tau))
            self.close = 0.0
            self.mouth = {k: v * math.exp(-dt / 0.060) for k, v in self.mouth.items()}   # lip shapes relax
            lock = 0.0
        if self.voice is not None and self.voice.finished:
            self.voice.stop()
            self.voice = None
        self.close = min(self.close, self.jaw)                        # 7.1: mouthClose <= jawOpen

        self.blink = self._blink_override if self._blink_override is not None else self._blink_value(now)

        # Head pitch follows stressed syllables, not the jaw (6A.3, 7.8).
        self.nod += (stress - self.nod) * (1.0 - math.exp(-dt / 0.12))
        pitch = 0.030 * math.sin(t * 0.9) + 0.035 * self.nod
        yaw = 0.060 * math.sin(t * 0.43 + 1.1)
        roll = 0.025 * math.sin(t * 0.31 + 0.4)
        n, h = self.NECK_SHARE, 1.0 - self.NECK_SHARE
        from . import meshy_visemes
        from .meshy_visemes import blend_emote
        speech = {"jawOpen": self.jaw, "mouthClose": self.close, **self.mouth}
        morphs = blend_emote(self.base_emote, speech, lock)          # Rule 3 (4.3)
        morphs["mouthClose"] = min(morphs.get("mouthClose", 0.0), morphs.get("jawOpen", 0.0))   # 7.1
        for eye in ("eyeBlinkLeft", "eyeBlinkRight"):
            morphs[eye] = max(self.blink, self.base_emote.get(eye, 0.0))
        if "hairBangsSway" in meshy_visemes.TARGETS:
            # Inertia: a damped spring pushed opposite to how fast the head (or the dragged model) turns.
            turn = yaw + self.yaw
            vel = 0.0 if self._prev_turn is None or dt <= 0 else (turn - self._prev_turn) / dt
            self._prev_turn = turn
            target = max(-1.0, min(1.0, -vel * 1.2)) + 0.12 * math.sin(t * 0.7)
            omega, zeta = 7.0, 0.35
            acc = -omega * omega * (self.bangs - target) - 2.0 * zeta * omega * self.bangs_vel
            self.bangs_vel += acc * dt
            self.bangs += self.bangs_vel * dt
            self.bangs = max(-1.0, min(1.0, self.bangs))
            morphs["hairBangsSway"] = self.bangs
        return {
            "bones": {"Neck": (pitch * n, yaw * n, roll * n), "Head": (pitch * h, yaw * h, roll * h)},
            "morphs": morphs,
            "yaw": self.yaw,
            "pitch": self.pitch,
        }
