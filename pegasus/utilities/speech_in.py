"""SpeechInService: transcription, wake-word routing, name correction, audio devices and volume.

Pegasus service 11 (Speech in). Consolidates custom_libs/speech2text.py,
voice_id_stt.py (transcription half), push2talk_stt.py, voice_input.py,
_recorder.py and the bin scripts @record, _first@listen, _realtimestt_pipeline.py,
rtstt_stream_audio.py, run_new_stt_module, start.recording and voice_utils,
plus the device/volume parts of becks_gold_standard's AudioService.

The live microphone listener the Delores UI uses (speech2textListener.py,
realtimestt_params.py, microphone.py) stays in place. This service works on
WAV bytes that a client sends, because a Pyro5 service on another machine
cannot open the caller's microphone.

Changes:
* Wake-word routing (speech2text.process_text) returns a decision
  (ignore / observe / acknowledge) instead of printing, and the exit word no
  longer calls os._exit on the server.
* Name correction uses fuzzy matching (difflib) against the known names; the
  old version ran Gemma-4 E2B for every name with temperature 0.005.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import difflib
import os
import re
import string
import threading

from pegasus.common import BeckService, expose, service_method, unwrap_pyro_bytes

from .speech_audio import read_wav


def words(text: str) -> list[str]:
    return text.translate(str.maketrans("", "", string.punctuation)).lower().split()


def route_utterance(text: str, wake_word: str) -> dict:
    """ignore (no wake word), acknowledge (starts with it; command follows) or observe (mentioned later)."""
    tokens = words(text)
    wake = wake_word.lower().strip()
    if not tokens:
        return {"action": "ignore", "text": ""}
    if wake not in tokens:
        return {"action": "ignore", "text": text.strip()}
    if tokens[0] == wake:
        command = re.sub(rf"^\W*{re.escape(wake)}\W*", "", text.strip(), flags=re.I)
        return {"action": "acknowledge", "text": command}
    return {"action": "observe", "text": text.strip()}


def closest_name(heard: str, names: list[str], cutoff: float = 0.5) -> dict:
    match = difflib.get_close_matches(heard.lower().strip(), [n.lower() for n in names], n=1, cutoff=cutoff)
    if not match:
        return {"heard": heard, "match": None, "score": 0.0}
    original = next(n for n in names if n.lower() == match[0])
    return {"heard": heard, "match": original,
            "score": round(difflib.SequenceMatcher(None, heard.lower(), match[0]).ratio(), 3)}


@expose
class SpeechInService(BeckService):
    object_id = "pegasus.speech_in"
    tier = "media"

    def __init__(self, asr_model: str = "openai/whisper-base") -> None:
        super().__init__()
        self._asr_model = os.environ.get("PEGASUS_ASR_MODEL", asr_model)
        self._asr = None
        self._lock = threading.Lock()

    def _pipe(self):
        with self._lock:
            if self._asr is None:
                from transformers import pipeline

                self._asr = pipeline("automatic-speech-recognition", model=self._asr_model)
            return self._asr

    @service_method
    def transcribe(self, wav, language: str | None = None) -> dict:
        """WAV bytes (16-bit PCM, any rate, mono or stereo) -> text."""
        samples, rate = read_wav(unwrap_pyro_bytes(wav))
        kwargs = {"generate_kwargs": {"language": language}} if language else {}
        result = self._pipe()({"raw": samples, "sampling_rate": rate}, **kwargs)
        return {"text": result["text"].strip(), "seconds": round(len(samples) / rate, 3), "model": self._asr_model}

    @service_method
    def route(self, text: str, wake_word: str = "") -> dict:
        """Wake-word routing of a transcript (default wake word: PEGASUS_WAKE_WORD or 'friday')."""
        return route_utterance(text, wake_word or os.environ.get("PEGASUS_WAKE_WORD", "friday"))

    @service_method
    def listen(self, wav, wake_word: str = "") -> dict:
        """Transcribe and route in one call (stt_keyword + speech2text.process_text)."""
        heard = self.transcribe(wav)
        return {**heard, **self.route(heard["text"], wake_word)}

    @service_method
    def correct_name(self, heard: str, names: list[str], cutoff: float = 0.5) -> dict:
        """Closest known name to a misheard one (autocorrect_voice_sample_name)."""
        return closest_name(heard, names, cutoff)

    @service_method
    def list_devices(self, kind: str = "input") -> list[dict]:
        """Audio devices on the service host ('input', 'output' or 'all')."""
        import sounddevice as sd

        out = []
        for idx, dev in enumerate(sd.query_devices()):
            if (kind == "input" and dev["max_input_channels"] <= 0) or \
                    (kind == "output" and dev["max_output_channels"] <= 0):
                continue
            out.append({"index": idx, "name": dev["name"], "inputs": dev["max_input_channels"],
                        "outputs": dev["max_output_channels"], "default_rate": dev["default_samplerate"]})
        return out

    @service_method
    def get_volume(self) -> dict:
        """Default PulseAudio/PipeWire output and its volume (0.0 to 1.0)."""
        import pulsectl

        with pulsectl.Pulse("pegasus") as pulse:
            name = pulse.server_info().default_sink_name
            sink = next((s for s in pulse.sink_list() if s.name == name), None)
            if sink is None:
                raise RuntimeError("[no_default_sink]")
            return {"sink": name, "volume": round(pulse.volume_get_all_chans(sink), 3), "muted": bool(sink.mute)}

    @service_method
    def set_volume(self, volume: float) -> dict:
        """Set the default output volume (0.0 to 1.0); e.g. duck while listening."""
        import pulsectl

        if not 0.0 <= volume <= 1.0:
            raise ValueError("[bad_argument] volume must be between 0.0 and 1.0")
        with pulsectl.Pulse("pegasus") as pulse:
            name = pulse.server_info().default_sink_name
            sink = next((s for s in pulse.sink_list() if s.name == name), None)
            if sink is None:
                raise RuntimeError("[no_default_sink]")
            pulse.volume_set_all_chans(sink, volume)
        return self.get_volume()

    @service_method(risk="read")
    def list_sinks(self) -> list[dict]:
        """Every PulseAudio/PipeWire output with its volume, mute state and whether it is the default."""
        import pulsectl

        with pulsectl.Pulse("pegasus") as pulse:
            default = pulse.server_info().default_sink_name
            return [{"index": int(s.index), "name": s.name, "description": s.description,
                     "volume": round(pulse.volume_get_all_chans(s), 3), "muted": bool(s.mute),
                     "is_default": s.name == default} for s in pulse.sink_list()]

    @service_method(risk="write")
    def set_mute(self, muted: bool, sink_name: str | None = None) -> dict:
        """Mute or unmute an output (default: the default sink). From Gideon's PulseAudioUtility."""
        import pulsectl

        with pulsectl.Pulse("pegasus") as pulse:
            target = sink_name or pulse.server_info().default_sink_name
            sink = next((s for s in pulse.sink_list() if s.name == target), None)
            if sink is None:
                raise RuntimeError(f"[not_found] audio output {target!r}")
            pulse.mute(sink, bool(muted))
        return {"sink": target, "muted": bool(muted)}
