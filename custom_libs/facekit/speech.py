"""Speech: audio + a speech descriptor -> mouth channels over time, played in sync with the audio clock.

The pipeline is the dashboard's, moved onto the Face channels:
  word times (descriptor, or Whisper, or text spread over the voice's loudness)
  -> espeak-ng IPA per word -> phoneme events -> the 14 visemes
  -> per-frame solver: silence gate, MBP seal (no-skip), stress and loudness gain, attack/decay filter,
     lip-shape lookahead, jaw cap, mouth_close <= jaw.
  A viseme track given in the descriptor (native names, Amazon Polly speech marks or Oculus/OVR names)
  replaces the phoneme step. With no timing at all the jaw follows the voice's loudness.

Audio: a path or bytes. WAV, raw PCM (descriptor "audio" says rate / channels / width), or anything
libsndfile or ffmpeg can decode (mp3, ogg, flac...). No audio: the descriptor's timing runs on the wall clock.

Descriptor (dict, JSON string, or path to a .json file); every key is optional:
    {
      "id": "utt-1",                      # echoed in events (one is made up if missing)
      "text": "Hello there.",             # the words, if known (captions; timed by Whisper or loudness)
      "words": [{"start": 0.0, "end": 0.42, "word": "Hello"}, ...],   # or [[start, end, word], ...]
      "visemes": [{"time": 0.0, "viseme": "SIL"}, {"time": 0.05, "viseme": "TDNL"}, ...],
      "marks": [ ...Amazon Polly speech marks: {"time": ms, "type": "word"|"viseme", "value": ...}... ],
      "audio": {"format": "wav"|"pcm"|"mp3"|..., "sample_rate": 24000, "channels": 1, "sample_width": 2},
      "expression": {"smile": 0.3},       # channels held while speaking (added to the face)
      "transcribe": true,                 # use Whisper when there is no text / no word times
      "play_audio": true,                 # false: the caller plays the audio; the mouth runs on the wall clock
      "t0": 1234.5,                       # with play_audio false: the time.monotonic() the caller's sound starts
      "queue": false,                     # true: wait for the current utterance instead of cutting it off
      "offset_ms": 0                      # + moves the mouth later, - earlier
    }
Times are seconds from the start of the audio (Polly marks: milliseconds, as Polly writes them).
"""
import bisect
import io
import json
import math
import os
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass

import numpy as np

from . import channels as C

from .engine import meshy_animation as _anim  # VoiceClip, VoicePlayer, Captions (internal, not the API)
from .engine import meshy_visemes as _vis  # espeak-ng IPA -> phonemes

JAW_CAP = 0.55                 # conversational jaw cap
MBP_MIN_S = 0.060              # bilabial seal hold
GATE_PAD_S = 0.040             # silence gate: speech only inside word spans +/- this
TAU_ATTACK_S, TAU_DECAY_S, TAU_GATE_S = 0.025, 0.060, 0.100
LOOKAHEAD_S = 0.050            # lip shapes of a coming rounded/spread viseme start this early
NOD_TAU_S, NOD_PITCH = 0.12, 0.035
LOWER_FACE = ("jaw", "lips_part", "mouth_close", "smile_L", "smile_R", "frown_L", "frown_R", "pucker", "funnel",
              "press", "roll_lower", "shrug_lower", "stretch_L", "stretch_R", "upper_up_L", "upper_up_R")
LOCK = {"SIL": 1.0, "MBP": 1.0, "FV": 0.9, "TH": 0.6, "TDNL": 0.5, "SZ": 0.8, "SHCH": 0.8, "KGNG": 0.4,
        "ER": 0.6, "UH": 0.4, "AA": 0.7, "EE": 0.7, "OO": 0.85, "OH": 0.75}       # how much a viseme owns the mouth
VOWELS = {"UH", "AA", "EE", "OO", "OH", "ER"}
ROUNDED_OR_SPREAD = {"OO", "OH", "ER", "SHCH", "EE"}

# Other viseme alphabets -> ours. Polly (sil p t S T f k i r s u @ a e E o O) and Oculus/OVR
# (sil PP FF TH DD kk CH SS nn RR aa E ih oh ou). Both use "E" for the vowel in "bed" (ours: UH).
VISEME_ALIASES = {
    "sil": "SIL", "p": "MBP", "t": "TDNL", "S": "SHCH", "T": "TH", "f": "FV", "k": "KGNG", "i": "EE",
    "r": "ER", "s": "SZ", "u": "OO", "@": "UH", "a": "AA", "e": "EE", "E": "UH", "o": "OH", "O": "OH",
    "PP": "MBP", "FF": "FV", "DD": "TDNL", "kk": "KGNG", "CH": "SHCH", "SS": "SZ", "nn": "TDNL",
    "RR": "ER", "aa": "AA", "ih": "EE", "oh": "OH", "ou": "OO",
}


def viseme_name(v):
    v = str(v)
    if v.upper() in C.VISEMES:
        return v.upper()
    if v in VISEME_ALIASES:
        return VISEME_ALIASES[v]
    raise ValueError(f"unknown viseme {v!r} (ours: {' '.join(C.VISEMES)}; Polly and OVR names also work)")


@dataclass
class Event:
    start: float
    end: float
    viseme: str
    stress: int = 0          # 1 primary, 2 secondary, 0 unstressed / consonant
    word: str = ""


# --------------------------------------------------------------------------------- descriptor

def load_descriptor(d):
    """dict, JSON string, bytes, or a path to a .json file -> dict (validated keys only)."""
    if d is None:
        d = {}
    elif isinstance(d, (bytes, bytearray)):
        d = json.loads(d.decode("utf-8"))
    elif isinstance(d, (str, os.PathLike)):
        s = os.fspath(d)
        if s.lstrip().startswith(("{", "[")):
            d = json.loads(s)
        else:
            with open(s, encoding="utf-8") as fh:
                d = json.load(fh)
    if isinstance(d, list):                       # a bare list of Polly speech marks
        d = {"marks": d}
    if not isinstance(d, dict):
        raise TypeError("descriptor must be a JSON object")
    known = {"id", "text", "words", "visemes", "marks", "audio", "expression", "transcribe", "play_audio", "t0",
             "queue", "offset_ms"}
    extra = set(d) - known
    if extra:
        raise ValueError(f"unknown descriptor keys: {sorted(extra)}")
    for n in (d.get("expression") or {}):
        if n not in C.CHANNELS and n not in C.GROUPS:
            raise ValueError(f"expression: unknown channel {n!r}")
    return dict(d)


def _words(d):
    out = []
    for w in d.get("words") or []:
        if isinstance(w, dict):
            out.append((float(w["start"]), float(w["end"]), str(w.get("word", w.get("text", "")))))
        else:
            a, b, t = w
            out.append((float(a), float(b), str(t)))
    marks = d.get("marks") or []
    mw = [m for m in marks if m.get("type") == "word"]
    for i, m in enumerate(mw):                    # Polly word marks: start time only; end = next word
        a = m["time"] / 1000.0
        b = mw[i + 1]["time"] / 1000.0 if i + 1 < len(mw) else a + max(0.25, 0.07 * len(str(m["value"])))
        out.append((a, b, str(m["value"])))
    return sorted((w for w in out if w[2].strip()), key=lambda w: w[0])


def _viseme_events(d):
    """Explicit viseme track (descriptor "visemes" or Polly viseme marks) -> Events, or None."""
    raw = [(float(v["time"]), viseme_name(v["viseme"]), float(v.get("weight", 1.0)))
           for v in d.get("visemes") or []]
    raw += [(m["time"] / 1000.0, viseme_name(m["value"]), 1.0) for m in d.get("marks") or [] if m.get("type") == "viseme"]
    if not raw:
        return None
    raw.sort()
    ev = []
    for i, (t, v, _) in enumerate(raw):
        end = raw[i + 1][0] if i + 1 < len(raw) else t + 0.12
        if v != "SIL" and end > t:
            ev.append(Event(t, end, v, 2 if v in VOWELS else 0))
    return ev


# -------------------------------------------------------------------------------------- audio

def load_audio(audio, spec=None):
    """path or bytes (or None) -> VoiceClip (None when there is no audio)."""
    if audio is None:
        return None
    spec = spec or {}
    if isinstance(audio, (str, os.PathLike)):
        with open(audio, "rb") as fh:
            data, origin = fh.read(), f"file {os.fspath(audio)}"
    elif isinstance(audio, (bytes, bytearray, memoryview)):
        data, origin = bytes(audio), f"bytes ({len(audio)} B)"
    else:
        raise TypeError(f"audio must be a path or bytes, not {type(audio).__name__}")
    fmt = str(spec.get("format", "")).lower()
    is_wav = data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    if is_wav or fmt in ("pcm", "raw", "s16le", "pcm_s16le"):
        clip = _anim.VoiceClip.from_source(data, int(spec.get("sample_rate", 24000)), int(spec.get("channels", 1)),
                                           int(spec.get("sample_width", 2)))
    elif fmt in ("", "wav") and not _compressed(data):
        raise ValueError("audio is not WAV; give descriptor audio.format (pcm, mp3, ogg, flac...)")
    else:
        samples, rate = _decode(data)
        clip = _anim.VoiceClip(samples, rate, origin)
    clip.origin = origin + (", WAV" if is_wav else f", {fmt or 'decoded'}")
    return clip


def _compressed(data):
    return data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2") or data[:4] in (b"OggS", b"fLaC")


def _decode(data):
    try:
        import soundfile as sf
        x, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
        return x, rate
    except Exception as exc:
        ff = shutil.which("ffmpeg")
        if ff is None:
            raise ValueError(f"cannot decode audio ({exc}); install ffmpeg") from exc
        out = subprocess.run([ff, "-v", "error", "-i", "pipe:0", "-f", "f32le", "-ac", "1", "-ar", "24000", "pipe:1"],
                             input=data, capture_output=True, timeout=60, check=False)
        if out.returncode != 0:
            raise ValueError(f"cannot decode audio: {out.stderr.decode(errors='replace')[:200]}") from exc
        return np.frombuffer(out.stdout, "<f4").reshape(-1, 1), 24000


def _timeline(words):
    """[(start, end, word)] -> Events via espeak-ng (the dashboard's phoneme rules, MBP floor included)."""
    return [Event(e.start, e.end, e.viseme, e.stress, e.word) for e in _vis.build_timeline(words)]


# ------------------------------------------------------------------------------------- solver

class Track:
    """Per-frame speech channels from viseme events (or, with no events, from the voice's loudness)."""

    def __init__(self, events, spans, clip=None):
        self.events = sorted(events or [], key=lambda e: e.start)
        self.starts = [e.start for e in self.events]
        self.spans = [(a - GATE_PAD_S, b + GATE_PAD_S) for a, b in spans]
        self.clip = clip
        self.recipes = C.VISEMES          # the model's viseme set (Face sets it when the utterance starts)
        self.state = {}
        self.lock = 0.0
        self.t_prev = None
        self.mbp_frames = {i: 0 for i, e in enumerate(self.events) if e.viseme == "MBP"}
        self.gain = self._vowel_gains(clip)
        self.loudness_only = not self.events

    def _vowel_gains(self, clip):
        if clip is None:
            return {}
        rms, hop = clip.rms, clip.hop_s
        floor = max(np.percentile(rms, 20), 10 ** (-50 / 20))
        ceil = max(np.percentile(rms, 95), floor * 1.5)
        out = {}
        for i, e in enumerate(self.events):
            if e.viseme in VOWELS:
                seg = rms[int(e.start / hop):max(int(e.start / hop) + 1, int(e.end / hop))]
                level = float(seg.mean()) if len(seg) else 0.0
                out[i] = float(np.clip((max(0.0, level - floor) / (ceil - floor)) ** 0.65, 0.0, 1.0))
        return out

    def _active(self, t):
        i = bisect.bisect_right(self.starts, t) - 1
        if i >= 0 and self.events[i].start <= t < self.events[i].end:
            return i, self.events[i]
        return None, None

    def _gated(self, t):
        return bool(self.spans) and not any(a <= t <= b for a, b in self.spans)

    def _target(self, t):
        i, e = self._active(t)
        if e is None or self._gated(t):
            return {}, True
        recipe = self.recipes[e.viseme]
        w = 1.0
        if e.viseme in VOWELS:
            w *= (1.15 if e.stress == 1 else 1.0 if e.stress == 2 else 0.85) * (0.6 + 0.4 * self.gain.get(i, 1.0))
        jaw = recipe.get("jaw", 0.0)
        if jaw:
            w = min(w, JAW_CAP / jaw)
        out = {n: a * w for n, a in recipe.items()}
        _, nxt = self._active(t + LOOKAHEAD_S)
        if nxt is not None and nxt is not e and nxt.viseme in ROUNDED_OR_SPREAD and e.viseme != "MBP":
            k = 1.0 - (nxt.start - t) / LOOKAHEAD_S
            for n, a in self.recipes[nxt.viseme].items():
                if n != "jaw":                           # lips only: the jaw stays with the current sound
                    out[n] = max(out.get(n, 0.0), a * k)
        return out, False

    def stress_pulse(self, t):
        _, e = self._active(t)
        if e is None or e.stress != 1 or e.end <= e.start:
            return 0.0
        return 0.5 - 0.5 * math.cos(2 * math.pi * (t - e.start) / (e.end - e.start))

    def step(self, t, dt):
        """Speech channel values at audio time t (seconds); dt is the frame step."""
        if self.loudness_only:
            goal = self.clip.jaw_at(t) if self.clip is not None else 0.0
            cur = self.state.get("jaw", 0.0)
            tau = TAU_ATTACK_S if goal > cur else TAU_DECAY_S
            self.state = {"jaw": cur + (goal - cur) * (1.0 - math.exp(-max(dt, 0.0) / tau))}
            self.lock = 0.0
            return dict(self.state)
        t_prev = self.t_prev if self.t_prev is not None else t - dt
        self.t_prev = t
        hit = [i for i in self.mbp_frames if self.events[i].start < t + dt / 2 and self.events[i].end > t_prev]
        if hit:                                          # no-skip rule: every MBP closes at least one frame
            self.state = {n: a for n, a in self.recipes["MBP"].items() if n != "mouth_close"}   # jaw shut
            self.lock = 1.0
            for i in hit:
                self.mbp_frames[i] += 1
            return dict(self.state)
        target, gated = self._target(t)
        _, e = self._active(t)
        self.lock = LOCK[e.viseme] if e is not None and not gated else 0.0
        for n in set(target) | set(self.state):
            goal, cur = target.get(n, 0.0), self.state.get(n, 0.0)
            tau = TAU_ATTACK_S if goal > cur else (TAU_GATE_S if gated else TAU_DECAY_S)
            self.state[n] = cur + (goal - cur) * (1.0 - math.exp(-max(dt, 0.0) / tau))
        self.state = {n: v for n, v in self.state.items() if v > 1e-4}
        out = dict(self.state)
        if "mouth_close" in out:
            out["mouth_close"] = min(out["mouth_close"], out.get("jaw", 0.0))
        return out


# ---------------------------------------------------------------------------------- utterance

class WallClock:
    """Stands in for the audio player when there is no audio to play."""

    def __init__(self, duration):
        self.duration = duration
        self.audio_ok = False
        self.t0 = None

    def start(self):
        self.t0 = time.monotonic()

    @property
    def elapsed(self):
        return 0.0 if self.t0 is None else time.monotonic() - self.t0

    @property
    def finished(self):
        return self.t0 is not None and self.elapsed >= self.duration + 0.2

    def stop(self):
        self.duration = -1.0


class Utterance:
    """One speak() call. Parses at once (errors raise here), prepares timing on a worker thread if Whisper
    or espeak are needed, then plays when Face starts it."""

    def __init__(self, descriptor=None, audio=None, text=None):
        d = load_descriptor(descriptor)
        if text is not None:
            d["text"] = text
        self.d = d
        self.id = str(d.get("id") or uuid.uuid4().hex[:8])
        self.queue = bool(d.get("queue", False))
        self.offset = float(d.get("offset_ms", 0)) / 1000.0
        self.expression = C.expand(d.get("expression") or {})
        self.clip = load_audio(audio, d.get("audio"))
        self.words = _words(d)
        self.events = _viseme_events(d)
        if self.clip is None and not self.words and not self.events:
            raise ValueError("speak needs audio, or a descriptor with word or viseme times")
        self.play_audio = bool(d.get("play_audio", True)) and self.clip is not None
        self.ready = self.failed = False
        self.error = None
        self.source = None                # where the timing came from, for the log and the events
        self.track = None
        self.player = None
        self.captions = []                # [(start, end, word)]
        self.prepare_s = 0.0
        threading.Thread(target=self._prepare, daemon=True).start()

    @property
    def duration(self):
        if self.clip is not None:
            return self.clip.duration
        ends = [w[1] for w in self.words] + [e.end for e in self.events or []]
        return max(ends) if ends else 0.0

    def _prepare(self):
        t0 = time.monotonic()
        try:
            d, clip, words = self.d, self.clip, self.words
            text = (d.get("text") or "").strip()
            whisper = d.get("transcribe", True) and clip is not None and _anim.Captions.whisper_available()
            if not words and clip is not None and not self.events:
                if text and whisper:
                    words, self.source = _anim.Captions.from_text_and_whisper(text, clip).words, "text timed by Whisper"
                elif text:
                    words, self.source = _anim.Captions.from_text(text, clip).words, "text spread over the voice"
                elif whisper:
                    words, self.source = _anim.Captions.from_whisper(clip).words, "Whisper transcription"
            elif words:
                self.source = "descriptor word times"
            self.captions = list(words)
            events, spans = self.events, [(a, b) for a, b, _ in words]
            if events:
                self.source = "descriptor visemes"
                if not spans:
                    spans = [(e.start, e.end) for e in events]
            elif words:
                try:
                    events = _timeline(words)
                except Exception as exc:  # noqa: BLE001  no espeak-ng: loudness fallback
                    self.source = f"{self.source}; loudness (no phonemes: {exc})"
                    events = []
            if not events and clip is None:
                raise ValueError("no phonemes could be made from the words, and there is no audio")
            if not events:
                self.source = (self.source + "; " if self.source else "") + "loudness"
            self.track = Track(events, spans, clip)
            self.ready = True
        except Exception as exc:  # noqa: BLE001  reported as an error event
            self.error = exc
            self.failed = True
        self.prepare_s = time.monotonic() - t0

    def start(self, parent=None):
        if self.play_audio:
            self.player = _anim.VoicePlayer(self.clip, parent)
        else:
            if self.d.get("t0") is not None:           # in step with the caller's sound, however late this starts
                # A future audio start delays the timeline; a past start advances it.
                self.offset = float(self.d["t0"]) - time.monotonic()
            self.player = WallClock(max(0.0, self.duration + self.offset))
        self.player.start()

    @property
    def elapsed(self):
        return 0.0 if self.player is None else self.player.elapsed - self.offset

    @property
    def finished(self):
        return self.player is not None and self.player.finished

    def stop(self):
        if self.player is not None:
            self.player.stop()

    def word_index(self, t):
        idx = -1
        for i, (a, _, _) in enumerate(self.captions):
            if a <= t:
                idx = i
            else:
                break
        return idx
