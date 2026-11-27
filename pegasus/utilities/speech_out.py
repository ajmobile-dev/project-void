"""SpeechOutService: text-to-speech with Pocket-TTS voices, emotions, effects and voice cloning.

Pegasus service 7 (Speech out). Consolidates custom_libs/text2speech.py,
pocket_tts_utils.py, ec2_pocket_tts_utils.py (an 88%-identical copy), emotts.py,
emo_text2speech.py, _tts_audio.py, audio_model.py, system_voice*.py and the bin
scripts speak, speaker.server, stream-pockettts.py, clone_voice, mk.safetensor,
_list.voices, plus the Flask REST speaker services (rest.server,
rest-speaker.service, pyro_speaker.service) that this Pyro5 service replaces.

The Void runtime's own TTS servers (custom_libs/tts_server.py,
bin/pockettts-streaming-server_v2.py, bin/xtts-server.py) are unchanged.

Behaviour:
* Returns WAV bytes (16-bit mono); the caller plays them. The old helpers
  played audio on the server's sound card.
* Emotion steering is the SouraTTS "EmoShift" method (a steering vector added
  to Pocket-TTS transformer layer 5), loaded from PEGASUS_SOURATTS_WEIGHTS
  (default ``voices/SouraTTS.pt`` under the data root) with
  ``torch.load(weights_only=True)``. SouraTTS: huggingface.co/Sourajit123/SouraTTS.
* Cloned voices are .safetensors voice states in PEGASUS_VOICE_DIR (default
  ``voice_safetensors``; the old code used /python/voice_safetensors).

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import os
import re
import threading

from pegasus.common import BeckService, expose, paths, service_method, unwrap_pyro_bytes, wrap_bytes

BUILTIN_VOICES = ("alba", "anna", "azelma", "bill_boerst", "caro_davy", "charles", "cosette", "eponine", "eve",
                  "fantine", "george", "jane", "javert", "jean", "marius")
EMOTIONS = ("angry", "disgust", "fear", "happy", "neutral", "sad")


def chunk_text(text: str, max_chars: int = 150) -> list[str]:
    """Split on sentence ends, then on commas/spaces, so each chunk stays under max_chars."""
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        while len(sentence) > max_chars:
            cut = max(sentence.rfind(", ", 0, max_chars), sentence.rfind(" ", 0, max_chars))
            cut = cut if cut > 0 else max_chars
            out.append(sentence[:cut].strip(" ,"))
            sentence = sentence[cut:].strip(" ,")
        if sentence:
            out.append(sentence)
    return out


def robotic(samples, sample_rate: int, carrier_hz: float = 50.0, mix: float = 0.6):
    """Ring-modulation 'robot' voice (a simpler stand-in for _tts_audio.process_robotic_voice)."""
    import numpy as np

    t = np.arange(len(samples)) / sample_rate
    wet = samples * np.sin(2 * np.pi * carrier_hz * t)
    out = (1 - mix) * samples + mix * wet
    peak = float(np.max(np.abs(out))) if len(out) else 0.0
    return out / peak if peak > 1.0 else out


@expose
class SpeechOutService(BeckService):
    object_id = "pegasus.speech_out"
    tier = "media"

    def __init__(self) -> None:
        super().__init__()
        self._model = None
        self._emo = None
        self._states: dict = {}
        self._lock = threading.Lock()

    # ---- models -----------------------------------------------------------------
    def _tts(self):
        with self._lock:
            if self._model is None:
                from pocket_tts import TTSModel

                self._model = TTSModel.load_model()
            return self._model

    def _emotion_layer(self):
        """Attach the EmoShift steering hook once; returns the layer, or None when weights are missing."""
        with self._lock:
            if self._emo is not None:
                return self._emo or None
            weights = paths.resolve(os.environ.get("PEGASUS_SOURATTS_WEIGHTS", "voices/SouraTTS.pt"))
            if not weights.exists():
                self._emo = False
                return None
            import torch
            from torch import nn

            class EmoShift(nn.Module):
                def __init__(self, hidden: int = 1024):
                    super().__init__()
                    self.steering_vectors = nn.ParameterDict({e: nn.Parameter(torch.zeros(hidden)) for e in EMOTIONS})
                    self.emotion, self.intensity = "neutral", 0.0

                def forward(self, x):
                    if self.emotion == "neutral" or self.intensity == 0.0:
                        return x
                    return x + self.intensity * self.steering_vectors[self.emotion].unsqueeze(0).unsqueeze(0)

            layer = EmoShift()
            layer.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
            layer.eval()
            model = self._model
            model.flow_lm.transformer.layers[5].register_forward_hook(lambda m, i, o: layer(o))
            self._emo = layer
            return layer

    def _voice_dir(self):
        return paths.ensure_dir(os.environ.get("PEGASUS_VOICE_DIR", "voice_safetensors"))

    def _state(self, voice: str):
        if voice not in self._states:
            model = self._tts()
            custom = self._voice_dir() / f"{voice}.safetensors"
            if custom.exists():
                self._states[voice] = model.get_state_for_audio_prompt(str(custom))
            elif voice in BUILTIN_VOICES:
                self._states[voice] = model.get_state_for_audio_prompt(voice)
            else:
                raise ValueError(f"[unknown_voice] {voice!r}; see voices()")
        return self._states[voice]

    # ---- API ----------------------------------------------------------------------
    @service_method
    def voices(self) -> dict:
        """Built-in Pocket-TTS voices, cloned voices and supported emotions."""
        cloned = sorted(p.stem for p in self._voice_dir().glob("*.safetensors"))
        return {"builtin": list(BUILTIN_VOICES), "cloned": cloned, "emotions": list(EMOTIONS)}

    @service_method
    def synthesize(self, text: str, voice: str = "eve", emotion: str = "neutral", intensity: float = 0.8,
                   pitch_steps: float = 0.0, echo: bool = False, robot: bool = False, max_chars: int = 150) -> dict:
        """Text -> WAV bytes. Emotion needs the SouraTTS weights; effects: pitch shift, echo, robot."""
        import numpy as np

        from .speech_audio import add_echo, pcm16_wav

        if not text.strip():
            raise ValueError("[bad_argument] text is empty")
        if emotion not in EMOTIONS:
            raise ValueError(f"[bad_argument] emotion must be one of {EMOTIONS}")
        model = self._tts()
        state = self._state(voice)
        layer = self._emotion_layer() if emotion != "neutral" else None
        if emotion != "neutral" and layer is None:
            raise FileNotFoundError("[missing_weights] emotion needs SouraTTS.pt at PEGASUS_SOURATTS_WEIGHTS")
        with self._lock:
            if self._emo:
                self._emo.emotion, self._emo.intensity = emotion, max(0.0, float(intensity))
            parts = [model.generate_audio(state, chunk).detach().cpu().numpy().squeeze()
                     for chunk in chunk_text(text, max_chars)]
            if self._emo:
                self._emo.emotion, self._emo.intensity = "neutral", 0.0
        rate = int(model.sample_rate)
        samples = np.concatenate(parts) if parts else np.zeros(0, dtype="float32")
        if pitch_steps:
            import librosa

            samples = librosa.effects.pitch_shift(samples, sr=rate, n_steps=pitch_steps, bins_per_octave=12)
        if robot:
            samples = robotic(samples, rate)
        if echo:
            samples = add_echo(samples, rate)
        return {"voice": voice, "emotion": emotion, "sample_rate": rate, "seconds": round(len(samples) / rate, 2),
                "wav": wrap_bytes(pcm16_wav(samples, rate))}

    @service_method
    def generate_music(self, prompt: str, duration_s: int = 30, model: str = "small-music") -> dict:
        """Music/SFX from a text prompt with Stable Audio (audio/__stable_audio, ai_audio/*); optional package."""
        from stable_audio_3 import StableAudioModel

        from .speech_audio import pcm16_wav

        sam = StableAudioModel.from_pretrained(model)
        audio = sam.generate(prompt=prompt, duration=int(duration_s))
        rate = int(getattr(sam, "sample_rate", 44100))
        samples = audio.detach().cpu().numpy() if hasattr(audio, "detach") else audio
        if getattr(samples, "ndim", 1) > 1:
            samples = samples.reshape(-1, samples.shape[-1]).mean(axis=0)
        return {"prompt": prompt, "sample_rate": rate, "wav": wrap_bytes(pcm16_wav(samples, rate))}

    @service_method
    def clone_voice(self, name: str, reference_wav, sample_text: str = "") -> dict:
        """Save a voice state from a reference WAV (clone_voice / mk.safetensor); optional sample render."""
        from pocket_tts import export_model_state

        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", name):
            raise ValueError("[bad_argument] name: letters, digits, '-' and '_'")
        src = self._voice_dir() / f"{name}.reference.wav"
        src.write_bytes(unwrap_pyro_bytes(reference_wav))
        model = self._tts()
        state = model.get_state_for_audio_prompt(audio_conditioning=str(src))
        dest = self._voice_dir() / f"{name}.safetensors"
        export_model_state(model_state=state, dest=str(dest))
        self._states.pop(name, None)
        out = {"voice": name, "saved": str(dest)}
        if sample_text:
            out["sample"] = self.synthesize(sample_text, voice=name)["wav"]
        return out
