"""Phase A viseme solver for the Meshy avatar (bug-fixes.md Sections 3, 4, 6A and 7).

Pipeline (no LLM in the loop, timeline known before playback):
  word spans (Captions, timed by Whisper)  ->  espeak-ng IPA per word  ->  phoneme events
  ->  14 visemes  ->  per-frame solver: silence gate, MBP seal (no-skip rule), stress/gain scaling,
      asymmetric exp() filter, mouthClose <= jawOpen clamp.

FULL_RECIPES selects the Section 3 column: True (Phase B GLB with the 12 extra mouth shapes) uses the
full ARKit recipes; False uses the 4-target fallback (jawOpen, mouthClose). The renderer logs and ignores
names the GLB does not have. mouthClose <= jawOpen is enforced in both modes.
"""

import math
import shutil
import subprocess
import sys
from dataclasses import dataclass

import numpy as np

JAW_CAP = 0.55                 # single conversational jawOpen cap for Phase A (6A.2)
MBP_MIN_S = 0.060              # bilabial seal hold (4.1)
GATE_PAD_S = 0.040             # silence gate: speech allowed only within word spans +/- this (7.5)
TAU_ATTACK_S = 0.025           # filter time constants (4.1, 7.3)
TAU_DECAY_S = 0.060
TAU_GATE_S = 0.100             # decay into SIL when the gate closes (4.2)
LOOKAHEAD_S = 0.050            # coarticulation lookahead for lip shapes (4.1)
CLOSED_EPS = 0.02              # "closed" = jawOpen - mouthClose <= this (7.9)


def _log(msg: str) -> None:
    print(f"[visemes] {msg}", file=sys.stderr, flush=True)


# ------------------------------------------------------------------------------ viseme table
# id: (lock priority, fallback {jawOpen, mouthClose}, full ARKit recipe for Phase B)
VISEMES = {
    "SIL":  (1.00, {"jawOpen": 0.00, "mouthClose": 0.00}, {}),
    "MBP":  (1.00, {"jawOpen": 0.00, "mouthClose": 0.00},
             {"mouthPressLeft": 0.45, "mouthPressRight": 0.45, "mouthRollLower": 0.20}),
    "FV":   (0.90, {"jawOpen": 0.10, "mouthClose": 0.08},
             {"mouthRollLower": 0.45, "mouthShrugLower": 0.55, "mouthUpperUpLeft": 0.18, "mouthUpperUpRight": 0.18}),
    "TH":   (0.60, {"jawOpen": 0.16, "mouthClose": 0.05}, {"mouthUpperUpLeft": 0.10, "mouthUpperUpRight": 0.10}),
    "TDNL": (0.50, {"jawOpen": 0.14, "mouthClose": 0.05}, {"mouthUpperUpLeft": 0.12, "mouthUpperUpRight": 0.12}),
    "SZ":   (0.80, {"jawOpen": 0.10, "mouthClose": 0.06},
             {"mouthStretchLeft": 0.30, "mouthStretchRight": 0.30, "mouthUpperUpLeft": 0.15, "mouthUpperUpRight": 0.15}),
    "SHCH": (0.80, {"jawOpen": 0.15, "mouthClose": 0.10},
             {"mouthFunnel": 0.55, "mouthPucker": 0.25, "mouthUpperUpLeft": 0.15, "mouthUpperUpRight": 0.15}),
    "KGNG": (0.40, {"jawOpen": 0.22, "mouthClose": 0.00}, {"mouthStretchLeft": 0.10, "mouthStretchRight": 0.10}),
    "ER":   (0.60, {"jawOpen": 0.22, "mouthClose": 0.05}, {"mouthFunnel": 0.45, "mouthPucker": 0.35}),
    "UH":   (0.40, {"jawOpen": 0.24, "mouthClose": 0.00}, {"mouthStretchLeft": 0.10, "mouthStretchRight": 0.10}),
    "AA":   (0.70, {"jawOpen": 0.52, "mouthClose": 0.00},
             {"mouthStretchLeft": 0.15, "mouthStretchRight": 0.15, "mouthUpperUpLeft": 0.10, "mouthUpperUpRight": 0.10}),
    "EE":   (0.70, {"jawOpen": 0.26, "mouthClose": 0.00},
             {"mouthSmileLeft": 0.42, "mouthSmileRight": 0.42, "mouthStretchLeft": 0.45, "mouthStretchRight": 0.45}),
    "OO":   (0.85, {"jawOpen": 0.18, "mouthClose": 0.15}, {"mouthPucker": 0.85, "mouthFunnel": 0.35}),
    "OH":   (0.75, {"jawOpen": 0.40, "mouthClose": 0.00}, {"mouthFunnel": 0.72, "mouthPucker": 0.30}),
}
VOWEL_VISEMES = {"UH", "AA", "EE", "OO", "OH", "ER"}
ROUNDED_OR_SPREAD = {"OO", "OH", "ER", "SHCH", "EE"}       # lookahead targets (4.1)
FULL_RECIPES = True            # use lip-shape recipes when the GLB has the shapes (see set_targets)

# Recipe set for the human head GLB (rendering-instructions.md Sections 3 and 4.1 shape names).
# Lip shapes come from its phoneme table; jawOpen / mouthClose keep the 4-target column above, so the
# bug-fixes.md rules (jaw cap 0.55, MBP = jaw 0 / close 0 seal, mouthClose <= jawOpen) still hold.
DOC_LIPS = {
    "SIL": {}, "MBP": {},
    "FV": {"mouthFrown": 0.22}, "TH": {"mouthSmile": 0.15}, "TDNL": {"mouthSmile": 0.15},
    "SZ": {"mouthSmile": 0.30}, "SHCH": {"mouthFunnel": 0.65, "mouthPucker": 0.30}, "KGNG": {"mouthSmile": 0.10},
    "ER": {"mouthFunnel": 0.45, "mouthPucker": 0.35}, "UH": {"mouthFunnel": 0.10}, "AA": {"mouthFunnel": 0.15},
    "EE": {"mouthSmile": 0.80}, "OO": {"mouthPucker": 0.95, "mouthFunnel": 0.25}, "OH": {"mouthFunnel": 0.70},
}
RECIPE_SET = "arkit"           # "arkit" (cyborg Phase B shapes), "doc" (human head), "fallback" (jaw only)
TARGETS = set()                # morph target names of the loaded GLB


def set_targets(names) -> None:
    """Pick the recipe set from the morph targets the loaded GLB has (called by the renderer)."""
    global RECIPE_SET, TARGETS
    names = set(names)
    TARGETS = names
    RECIPE_SET = "arkit" if "mouthPressLeft" in names else ("doc" if "mouthSmile" in names else "fallback")
    _log(f"recipe set: {RECIPE_SET}")


def lips(viseme: str) -> dict:
    if not FULL_RECIPES or RECIPE_SET == "fallback":
        return {}
    return dict(DOC_LIPS[viseme] if RECIPE_SET == "doc" else VISEMES[viseme][2])
# Section 3 full-recipe jawOpen per viseme (TH without tongueOut, 7.2); all still capped at JAW_CAP.
FULL_JAW = {"SIL": 0.0, "MBP": 0.0, "FV": 0.10, "TH": 0.18, "TDNL": 0.14, "SZ": 0.08, "SHCH": 0.14,
            "KGNG": 0.22, "ER": 0.22, "UH": 0.24, "AA": 0.52, "EE": 0.26, "OO": 0.18, "OH": 0.42}

# IPA (espeak-ng, en-us) -> viseme. Multi-character symbols are matched first.
# Diphthongs follow the split rule (3, 7.8): AY, AW, OW, OY.
DIPHTHONGS = {"aɪ": (("AA", 0.65), ("EE", 0.35)), "aʊ": (("AA", 0.60), ("OO", 0.40)),
              "oʊ": (("OH", 0.65), ("OO", 0.35)), "əʊ": (("OH", 0.65), ("OO", 0.35)),
              "ɔɪ": (("OH", 0.55), ("EE", 0.45))}
MULTI = {"tʃ": "SHCH", "dʒ": "SHCH", "eɪ": "EE", "ɪə": "EE", "eə": "UH", "ʊə": "OO"}
SINGLE = {
    "m": "MBP", "b": "MBP", "p": "MBP",
    "f": "FV", "v": "FV",
    "θ": "TH", "ð": "TH",
    "t": "TDNL", "d": "TDNL", "n": "TDNL", "l": "TDNL", "ɾ": "TDNL", "ɫ": "TDNL", "n̩": "TDNL",
    "s": "SZ", "z": "SZ",
    "ʃ": "SHCH", "ʒ": "SHCH",
    "k": "KGNG", "ɡ": "KGNG", "g": "KGNG", "ŋ": "KGNG", "h": "KGNG", "x": "KGNG", "ʔ": "KGNG",
    "ɹ": "ER", "r": "ER", "ɚ": "ER", "ɝ": "ER", "ɜ": "ER",
    "ə": "UH", "ʌ": "UH", "ɛ": "UH", "ʊ": "UH", "ɐ": "UH", "ᵻ": "UH", "e": "UH",
    "ɑ": "AA", "æ": "AA", "a": "AA", "ɒ": "OH",
    "i": "EE", "ɪ": "EE", "j": "EE",
    "u": "OO", "w": "OO",
    "o": "OH", "ɔ": "OH",
}
VOWEL_IPA = set("əʌɛʊɐᵻeɑæaɒiɪuoɔɚɝɜ")
IGNORE = set("ː ˑ‿-_'̩̯.")


@dataclass
class Event:
    start: float
    end: float
    viseme: str
    stress: int          # 1 primary, 2 secondary, 0 unstressed / consonant
    word: str
    phone: str


# ---------------------------------------------------------------------------------- phonemes

_ipa_cache = {}


def ipa_for_word(word: str) -> str:
    key = "".join(ch for ch in word.lower() if ch.isalnum() or ch == "'")
    if not key:
        return ""
    if key not in _ipa_cache:
        exe = shutil.which("espeak-ng")
        if exe is None:
            raise RuntimeError("espeak-ng is not installed")
        out = subprocess.run([exe, "-q", "--ipa", "-v", "en-us", key], capture_output=True, text=True, timeout=5)
        _ipa_cache[key] = out.stdout.strip().replace("\n", " ")
    return _ipa_cache[key]


def phonemes(ipa: str):
    """IPA string -> list of (phone, [(viseme, fraction)], stress, is_vowel)."""
    out, stress, i = [], 0, 0
    while i < len(ipa):
        ch = ipa[i]
        if ch == "ˈ":
            stress, i = 1, i + 1
            continue
        if ch == "ˌ":
            stress, i = 2, i + 1
            continue
        if ch in IGNORE or ch.isspace():
            i += 1
            continue
        two = ipa[i:i + 2]
        if two in DIPHTHONGS:
            out.append((two, list(DIPHTHONGS[two]), stress, True))
            stress, i = 0, i + 2
            continue
        if two in MULTI:
            vow = two[0] in VOWEL_IPA
            out.append((two, [(MULTI[two], 1.0)], stress if vow else 0, vow))
            stress = 0 if vow else stress
            i += 2
            continue
        if ch in SINGLE:
            vow = ch in VOWEL_IPA
            out.append((ch, [(SINGLE[ch], 1.0)], stress if vow else 0, vow))
            if vow:
                stress = 0
        i += 1
    return out


def build_timeline(words):
    """words: [(start_s, end_s, text)] -> sorted list of Event covering every word span."""
    events = []
    for ws, we, text in words:
        ph = phonemes(ipa_for_word(text))
        if not ph or we <= ws:
            continue
        dur = we - ws
        weights = np.array([2.0 if p[3] else 1.0 for p in ph])
        lengths = weights / weights.sum() * dur
        # MBP floor: steal time from the neighbouring vowel (next first), keeping it >= 30 ms.
        for k, p in enumerate(ph):
            if p[1][0][0] != "MBP" or lengths[k] >= MBP_MIN_S:
                continue
            need = min(MBP_MIN_S, dur * 0.5) - lengths[k]
            for n in (k + 1, k - 1, k + 2, k - 2):
                if need <= 0:
                    break
                if 0 <= n < len(ph) and ph[n][3]:
                    take = min(need, max(0.0, lengths[n] - 0.030))
                    lengths[n] -= take
                    lengths[k] += take
                    need -= take
        t = ws
        for (phone, parts, stress, is_vowel), length in zip(ph, lengths):
            sub_t = t
            for viseme, frac in parts:
                events.append(Event(sub_t, sub_t + length * frac, viseme, stress if is_vowel else 0, text, phone))
                sub_t += length * frac
            t += length
    events.sort(key=lambda e: e.start)
    return events


# ------------------------------------------------------------------------------------ solver

def blend_emote(base_emote: dict, speech: dict, lock: float) -> dict:
    """Rule 3 (4.3): upper face passes through, lower face emote attenuated by lock priority.
    Inert in Phase A: no emote source and no lower-face emote targets exist yet."""
    upper = ("eyeBlink", "brow", "eyeSquint", "cheek", "eyeWide", "eyeLook")
    out = dict(speech)
    for name, value in base_emote.items():
        if name.startswith(upper):
            out[name] = value
        else:
            out[name] = min(1.0, max(0.0, value * (1.0 - 0.70 * lock) + speech.get(name, 0.0)))
    return out


class VisemeSolver:
    """Per-frame mouth weights from a phoneme timeline, frame-rate independent."""

    def __init__(self, events, words, clip=None, debug=False) -> None:
        self.events = events
        self.spans = [(a - GATE_PAD_S, b + GATE_PAD_S) for a, b, _ in words]
        self.debug = debug
        self.lock = 0.0                           # lock priority of the active viseme (Rule 3)
        self.state = {"jawOpen": 0.0, "mouthClose": 0.0}
        self.t_prev = None
        self.violations = 0                       # mouthClose > jawOpen before the final clamp
        self.mbp_frames = {i: 0 for i, e in enumerate(events) if e.viseme == "MBP"}
        self._gain = self._vowel_gains(clip)

    def _vowel_gains(self, clip):
        """0.65-gamma energy compression per vowel event (4.2, 7.5, 7.6); 1.0 without a clip."""
        gains = {}
        if clip is None or not hasattr(clip, "rms"):
            return gains
        rms, hop = clip.rms, clip.hop_s
        floor = max(np.percentile(rms, 20), 10 ** (-50 / 20))
        ceil = max(np.percentile(rms, 95), floor * 1.5)
        for i, e in enumerate(self.events):
            if e.viseme in VOWEL_VISEMES:
                seg = rms[int(e.start / hop):max(int(e.start / hop) + 1, int(e.end / hop))]
                level = float(seg.mean()) if len(seg) else 0.0
                gains[i] = float(np.clip((max(0.0, level - floor) / (ceil - floor)) ** 0.65, 0.0, 1.0))
        return gains

    def _active(self, t):
        for i, e in enumerate(self.events):
            if e.start <= t < e.end:
                return i, e
            if e.start > t:
                break
        return None, None

    def _gated(self, t):
        return not any(a <= t <= b for a, b in self.spans)

    def _target(self, t):
        i, e = self._active(t)
        if e is None or self._gated(t):
            return dict(VISEMES["SIL"][1]), True
        weights = dict(VISEMES[e.viseme][1])
        if FULL_RECIPES and RECIPE_SET == "arkit":         # lip shapes carry the shaping; no mouthClose
            weights = {"jawOpen": FULL_JAW[e.viseme], "mouthClose": 0.0}
        if e.viseme in VOWEL_VISEMES:
            stress = 1.15 if e.stress == 1 else (1.0 if e.stress == 2 else 0.85)
            gain = self._gain.get(i, 1.0)
            weights["jawOpen"] *= stress * (0.6 + 0.4 * gain)
        weights["jawOpen"] = min(weights["jawOpen"], JAW_CAP)
        recipe = lips(e.viseme)
        if recipe or RECIPE_SET != "fallback":
            j, nxt = self._active(t + LOOKAHEAD_S)
            if nxt is not None and nxt is not e and nxt.viseme in ROUNDED_OR_SPREAD and e.viseme != "MBP":
                k = 1.0 - (nxt.start - t) / LOOKAHEAD_S
                for name, v in lips(nxt.viseme).items():
                    recipe[name] = max(recipe.get(name, 0.0), v * k)
            weights.update(recipe)
        return weights, False

    def stress_pulse(self, t) -> float:
        """0..1 raised-cosine pulse over primary-stressed vowels, for head pitch (6A.3)."""
        _, e = self._active(t)
        if e is None or e.stress != 1 or e.end <= e.start:
            return 0.0
        x = (t - e.start) / (e.end - e.start)
        return 0.5 - 0.5 * math.cos(2 * math.pi * x)

    def weights(self, t_now: float, dt: float) -> dict:
        t_prev = self.t_prev if self.t_prev is not None else t_now - dt
        self.t_prev = t_now
        # No-skip rule (7.3): any MBP window overlapping (t_prev, t_now + dt/2] closes this frame.
        hit = [i for i in self.mbp_frames if self.events[i].start < t_now + dt / 2 and self.events[i].end > t_prev]
        if hit:
            self.state = {k: 0.0 for k in self.state}            # snap, unfiltered
            self.state.update(lips("MBP"))                      # lips pressed and rolled in (arkit set)
            self.lock = 1.0
            for i in hit:
                self.mbp_frames[i] += 1
            return dict(self.state)
        target, gated = self._target(t_now)
        _, active = self._active(t_now)
        self.lock = VISEMES[active.viseme][0] if (active is not None and not gated) else 0.0
        for name in set(target) | set(self.state):                # shapes not in the target relax to 0
            goal = target.get(name, 0.0)
            cur = self.state.get(name, 0.0)
            tau = TAU_ATTACK_S if goal > cur else (TAU_GATE_S if gated else TAU_DECAY_S)
            self.state[name] = cur + (goal - cur) * (1.0 - math.exp(-max(dt, 0.0) / tau))
        if self.state["mouthClose"] > self.state["jawOpen"]:
            self.violations += 1
        self.state["mouthClose"] = min(self.state["mouthClose"], self.state["jawOpen"])   # 7.1 final clamp
        if self.debug:
            assert self.state["mouthClose"] <= self.state["jawOpen"] + 1e-9
        return dict(self.state)

    def mbp_report(self):
        """[(word, phone, start_s, closed_frames)] for every MBP event."""
        return [(self.events[i].word, self.events[i].phone, self.events[i].start, n) for i, n in self.mbp_frames.items()]
