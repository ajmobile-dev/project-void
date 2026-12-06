"""Animation and voice for the Meshy model in Column 3 of vulkan_window.py.

VoiceClip   decodes a voice source: a WAV file path, WAV bytes, or raw PCM bytes.
VoicePlayer plays a clip through QtMultimedia and reports the playback clock.
MeshyAnimator produces one pose per frame: idle head sway, random blinks, mouse-drag rotation,
            and jawOpen driven by the voice loudness. set_jaw()/set_blink() let other code
            (for example TTS lip-sync) override the face directly.
"""

import math
import os
import random
import struct
import sys
import time

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QElapsedTimer, QIODevice
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

ENVELOPE_HOP_S = 0.010          # loudness envelope resolution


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
        hop = max(1, int(self.sample_rate * ENVELOPE_HOP_S))
        frames = len(mono) // hop
        rms = np.sqrt((mono[: frames * hop].reshape(frames, hop) ** 2).mean(axis=1)) if frames else np.zeros(1)
        ref = np.percentile(rms[rms > 1e-4], 95) if np.any(rms > 1e-4) else 1.0
        level = np.clip(rms / max(ref, 1e-6), 0.0, 1.5)
        self.jaw_curve = np.clip((level - 0.12) / 0.88, 0.0, 1.0) ** 0.8 * 0.9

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
        return self._clock.elapsed() / 1000.0 if self._clock.isValid() else 0.0

    @property
    def finished(self) -> bool:
        return self.elapsed >= self.clip.duration + 0.15

    def stop(self) -> None:
        if self.sink is not None:
            self.sink.stop()


# --------------------------------------------------------------------------------- animation

class MeshyAnimator:
    """Builds the per-frame pose dict consumed by MeshyModelRenderer.render()."""

    NECK_SHARE = 0.4                       # Neck takes 40% of head rotation, Head 60%

    def __init__(self) -> None:
        self._t0 = time.monotonic()
        self._last = self._t0
        self.voice = None                  # VoicePlayer while speaking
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
        close, hold, open_ = 0.07, 0.04, 0.11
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

        target_jaw = 0.0
        if self.voice is not None:
            target_jaw = self.voice.clip.jaw_at(self.voice.elapsed)
            if self.voice.finished:
                self.voice.stop()
                self.voice = None
        if self._jaw_override is not None:
            target_jaw = self._jaw_override
        rate = 28.0 if target_jaw > self.jaw else 14.0          # quick attack, softer release
        self.jaw += (target_jaw - self.jaw) * min(1.0, dt * rate)

        self.blink = self._blink_override if self._blink_override is not None else self._blink_value(now)

        pitch = 0.030 * math.sin(t * 0.9) + 0.05 * self.jaw     # slight nod while talking
        yaw = 0.060 * math.sin(t * 0.43 + 1.1)
        roll = 0.025 * math.sin(t * 0.31 + 0.4)
        n, h = self.NECK_SHARE, 1.0 - self.NECK_SHARE
        return {
            "bones": {"Neck": (pitch * n, yaw * n, roll * n), "Head": (pitch * h, yaw * h, roll * h)},
            "morphs": {"jawOpen": self.jaw, "eyeBlinkLeft": self.blink, "eyeBlinkRight": self.blink},
            "yaw": self.yaw,
            "pitch": self.pitch,
        }
