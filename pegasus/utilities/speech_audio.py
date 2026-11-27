"""WAV helpers shared by the speech services (from becks_gold_standard AudioService).

Author: Beck (Claude, Claude Code), 2026-11-26/27.
"""

from __future__ import annotations

import io
import wave


def pcm16_wav(samples, sample_rate: int) -> bytes:
    """Float samples in [-1, 1] (or int16) -> mono 16-bit WAV bytes."""
    import numpy as np

    arr = np.asarray(samples)
    if arr.dtype != np.int16:
        arr = np.clip(arr.astype("float32"), -1.0, 1.0)
        arr = (arr * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(arr.tobytes())
    return buf.getvalue()


def read_wav(data: bytes):
    """WAV bytes -> (float32 mono samples, sample_rate)."""
    import numpy as np

    with wave.open(io.BytesIO(data), "rb") as wf:
        rate, width, channels = wf.getframerate(), wf.getsampwidth(), wf.getnchannels()
        frames = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError("[unsupported_audio] only 16-bit PCM WAV is supported")
    samples = np.frombuffer(frames, dtype=np.int16).astype("float32") / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, rate


def add_echo(signal, sample_rate: int, delay_seconds: float = 0.05, decay: float = 0.5):
    """The echo effect from audio/speech, unchanged."""
    import numpy as np

    delay = int(delay_seconds * sample_rate)
    out = np.zeros(len(signal) + delay, dtype="float32")
    out[: len(signal)] += signal
    out[delay:] += decay * signal
    peak = float(np.max(np.abs(out))) if len(out) else 0.0
    return out / peak if peak > 1.0 else out
