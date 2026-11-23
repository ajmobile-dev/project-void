#!/usr/bin/env python
from __future__ import annotations

import io
import wave
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import sherpa_onnx

if TYPE_CHECKING:
    import torch


class VoiceDatabase:
    def __init__(
        self,
        wav_dir: str | Path,
        model_path: str | Path = "/python/core_models/onnx/wespeaker_en_voxceleb_CAM++.onnx",
        threshold: float = 0.5,
        sample_rate: int = 16000,
        num_threads: int = 4,
    ) -> None:
        self.wav_dir = Path(wav_dir)
        self.threshold = threshold
        self.sample_rate = sample_rate
        self.embeddings: dict[str, np.ndarray] = {}

        if not self.wav_dir.is_dir():
            raise FileNotFoundError(f"Directory not found: {self.wav_dir}")

        config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_path),
            num_threads=num_threads,
            provider="cpu",
        )
        if not config.validate():
            raise ValueError(f"Invalid sherpa-onnx config: {config}")

        self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
        self._load_directory()

    def _load_directory(self) -> None:
        for wav_path in sorted(self.wav_dir.glob("*.wav")):
            samples, sr = self._read_wav(wav_path)
            emb = self._extract_embedding(samples, sr)
            if emb is not None:
                self.embeddings[wav_path.stem] = emb

    @staticmethod
    def _read_wav(source: Path | io.BytesIO) -> tuple[np.ndarray, int]:
        with wave.open(str(source) if isinstance(source, Path) else source, "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())

        if sampwidth == 2:
            samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif sampwidth == 4:
            samples = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")

        if n_channels > 1:
            samples = samples.reshape(-1, n_channels).mean(axis=1)

        return samples, sr

    def _to_float32_mono(self, audio: bytes | np.ndarray | torch.Tensor) -> tuple[np.ndarray, int]:
        if isinstance(audio, bytes):
            if audio[:4] == b"RIFF":
                return self._read_wav(io.BytesIO(audio))
            # Assume raw 16-bit signed PCM mono at self.sample_rate
            samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
            return samples, self.sample_rate

        if hasattr(audio, "detach"):  # torch.Tensor without requiring torch at runtime
            arr = audio.detach().cpu().numpy()
        elif isinstance(audio, np.ndarray):
            arr = audio
        else:
            raise TypeError(f"Unsupported audio type: {type(audio).__name__}")

        if arr.ndim > 1:
            arr = arr.mean(axis=0 if arr.shape[0] <= 2 else -1)

        if np.issubdtype(arr.dtype, np.integer):
            arr = arr.astype(np.float32) / np.iinfo(arr.dtype).max
        else:
            arr = arr.astype(np.float32, copy=False)

        return np.ascontiguousarray(arr), self.sample_rate

    def _extract_embedding(self, samples: np.ndarray, sample_rate: int) -> np.ndarray | None:
        stream = self._extractor.create_stream()
        stream.accept_waveform(sample_rate=sample_rate, waveform=samples)
        stream.input_finished()

        if not self._extractor.is_ready(stream):
            return None

        emb = np.asarray(self._extractor.compute(stream), dtype=np.float32)
        norm = np.linalg.norm(emb)
        return emb / norm if norm > 0 else None

    def verify(self, audio: bytes | np.ndarray | torch.Tensor) -> str:
        if not self.embeddings:
            return "unknown"

        samples, sr = self._to_float32_mono(audio)
        query_emb = self._extract_embedding(samples, sr)
        if query_emb is None:
            return "unknown"

        best_name = "unknown"
        best_score = self.threshold

        for name, ref_emb in self.embeddings.items():
            # Embeddings are L2-normalized, so dot product == cosine similarity
            score = float(np.dot(query_emb, ref_emb))
            if score >= best_score:
                best_score = score
                best_name = name

        return best_name


if __name__ == "__main__":
    db = VoiceDatabase(wav_dir="/python/voice_ids")
    print(list(db.embeddings.keys()))  # ['alice', 'bob']

    #speaker = db.verify(mic_audio_chunk)  # bytes (PCM16 or WAV), np.ndarray, or torch.Tensor
    #print(speaker)