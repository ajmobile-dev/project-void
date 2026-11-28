"""
Media helpers: bytes from Pyro5, camera MJPEG, images and raw audio -> llama-server chat content parts.
Pure functions (copied from Gemma4Server's static helpers so this package doesn't import gemma4_server).
"""

from __future__ import annotations

import base64
import struct
from typing import Any

import numpy


def unwrap_bytes(payload: Any) -> bytes:
    """Pyro5's serpent sends bytes as {"data": base64, "encoding": "base64"}."""
    if payload is None:
        return b""
    if isinstance(payload, (bytes, bytearray, memoryview)):
        return bytes(payload)
    if isinstance(payload, dict) and "data" in payload:
        data = payload["data"]
        return base64.b64decode(data) if isinstance(data, str) else bytes(data)
    if isinstance(payload, str):
        return base64.b64decode(payload)
    raise TypeError(f"expected bytes, got {type(payload).__name__}")


def jpeg_frames(motion_jpeg: bytes, max_frames: int) -> list[bytes]:
    """Splits concatenated JPEGs at each start-of-image marker and samples at most max_frames, in order."""
    frames = [b"\xff\xd8" + part for part in motion_jpeg.split(b"\xff\xd8")[1:] if part]
    if not frames:
        raise ValueError("no JPEG frames (0xFFD8 markers) in the video payload")
    if len(frames) > max_frames > 0:
        step = len(frames) / max_frames
        frames = [frames[int(i * step)] for i in range(max_frames)]
    return frames


def image_format(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    raise ValueError("unrecognised image format (expected JPEG, PNG, WebP or GIF)")


def image_part(data: bytes, fmt: str = "") -> dict:
    fmt = fmt or image_format(data)
    return {"type": "image_url", "image_url": {"url": f"data:image/{fmt};base64,{base64.b64encode(data).decode('ascii')}"}}


def pcm16_wav(audio: numpy.ndarray, sample_rate: int) -> bytes:
    arr = numpy.asarray(audio)
    if arr.ndim > 1 and arr.shape[0] < arr.shape[1]:      # (channels, samples) -> (samples, channels)
        arr = arr.T
    channels = 1 if arr.ndim == 1 else arr.shape[1]
    if numpy.issubdtype(arr.dtype, numpy.floating):
        pcm = (numpy.clip(arr, -1.0, 1.0) * 32767.0).astype(numpy.int16)
    elif arr.dtype == numpy.int32:
        pcm = (arr >> 16).astype(numpy.int16)
    else:
        pcm = arr.astype(numpy.int16, copy=False)
    raw = pcm.tobytes()
    header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(raw), b"WAVE", b"fmt ", 16, 1, channels,
                         sample_rate, sample_rate * channels * 2, channels * 2, 16, b"data", len(raw))
    return header + raw


def audio_part(raw: bytes, sample_rate: int, dtype: str, shape) -> dict:
    """Raw numpy audio bytes -> an input_audio part (WAV, 16-bit)."""
    arr = numpy.frombuffer(raw, dtype=numpy.dtype(dtype)).reshape(tuple(shape))
    wav = pcm16_wav(arr, int(sample_rate))
    return {"type": "input_audio", "input_audio": {"data": base64.b64encode(wav).decode("ascii"), "format": "wav"}}
