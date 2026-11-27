"""SpeakerIdService: who is speaking? Enrol voices and identify or compare speakers.

Pegasus service 11 (Speech in and speaker ID). Consolidates
custom_libs/voicedb.py (sherpa-onnx CAM++ embeddings, the newest approach),
voice_service.py and _configs/voice_service.py (pyannote), _speech_brain.py
(SpeechBrain) and bin/compare_voice_files. One embedding backend is used:
sherpa-onnx with the WeSpeaker CAM++ model, as in voicedb.py.

Paths: PEGASUS_SPEAKER_MODEL (default
``core_models/onnx/wespeaker_en_voxceleb_CAM++.onnx`` under the data root) and
PEGASUS_VOICE_IDS (default ``voice_ids``) with one <name>.wav per person.

Note: the Void project's newer voice-ID work (Steve's E2B adapter) lives in
ai-python and is not part of this repository.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import os
import re
import threading

from pegasus.common import BeckService, expose, paths, service_method, unwrap_pyro_bytes

from .speech_audio import read_wav


def rank(query, refs: dict, threshold: float) -> dict:
    """Cosine scores of a normalised query against normalised references."""
    import numpy as np

    scores = sorted(((float(np.dot(query, v)), k) for k, v in refs.items()), reverse=True)
    best = scores[0] if scores else (0.0, "unknown")
    return {"speaker": best[1] if best[0] >= threshold else "unknown", "score": round(best[0], 4),
            "candidates": [{"name": n, "score": round(s, 4)} for s, n in scores[:5]]}


@expose
class SpeakerIdService(BeckService):
    object_id = "pegasus.speaker_id"
    tier = "media"

    def __init__(self, threshold: float = 0.5) -> None:
        super().__init__()
        self._threshold = threshold
        self._extractor = None
        self._refs: dict = {}
        self._lock = threading.Lock()

    def _ids_dir(self):
        return paths.ensure_dir(os.environ.get("PEGASUS_VOICE_IDS", "voice_ids"))

    def _ext(self):
        with self._lock:
            if self._extractor is None:
                import sherpa_onnx

                model = paths.resolve(os.environ.get("PEGASUS_SPEAKER_MODEL",
                                                     "core_models/onnx/wespeaker_en_voxceleb_CAM++.onnx"),
                                      must_exist=True)
                cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=4, provider="cpu")
                if not cfg.validate():
                    raise ValueError(f"[bad_model] {model}")
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
                self._reload()
            return self._extractor

    def _embed(self, samples, rate: int):
        import numpy as np

        stream = self._extractor.create_stream()
        stream.accept_waveform(sample_rate=rate, waveform=samples)
        stream.input_finished()
        if not self._extractor.is_ready(stream):
            return None
        emb = np.asarray(self._extractor.compute(stream), dtype=np.float32)
        n = float(np.linalg.norm(emb))
        return emb / n if n > 0 else None

    def _reload(self) -> None:
        refs = {}
        for wav in sorted(self._ids_dir().glob("*.wav")):
            samples, rate = read_wav(wav.read_bytes())
            emb = self._embed(samples, rate)
            if emb is not None:
                refs[wav.stem] = emb
        self._refs = refs

    @service_method
    def speakers(self) -> list[str]:
        self._ext()
        return sorted(self._refs)

    @service_method
    def identify(self, wav) -> dict:
        """Best-matching enrolled speaker for a WAV clip, or 'unknown' below the threshold."""
        self._ext()
        samples, rate = read_wav(unwrap_pyro_bytes(wav))
        emb = self._embed(samples, rate)
        if emb is None:
            return {"speaker": "unknown", "score": 0.0, "candidates": [], "reason": "clip too short"}
        return rank(emb, self._refs, self._threshold)

    @service_method
    def compare(self, wav_a, wav_b) -> dict:
        """Similarity of two clips (compare_voice_files)."""
        import numpy as np

        self._ext()
        a = self._embed(*read_wav(unwrap_pyro_bytes(wav_a)))
        b = self._embed(*read_wav(unwrap_pyro_bytes(wav_b)))
        if a is None or b is None:
            raise ValueError("[too_short] a clip is too short for an embedding")
        score = float(np.dot(a, b))
        return {"similarity": round(score, 4), "same_speaker": score >= self._threshold}

    @service_method
    def enroll(self, name: str, wav) -> dict:
        """Add or replace a person's reference clip."""
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", name):
            raise ValueError("[bad_argument] name: letters, digits, '-' and '_'")
        self._ext()
        data = unwrap_pyro_bytes(wav)
        if self._embed(*read_wav(data)) is None:
            raise ValueError("[too_short] clip too short to enrol")
        (self._ids_dir() / f"{name}.wav").write_bytes(data)
        with self._lock:
            self._reload()
        return {"name": name, "speakers": len(self._refs)}
