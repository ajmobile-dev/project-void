"""Named face channels and how they reach a model.

Every movement of the face and head is a channel with a value. Angles are in radians, the rest 0..1.
Side names follow the model: L = the model's own left (+X), as in eyeBlinkLeft.

A raw (unrigged) head shows the channels through the morph targets built in memory (rig.py) and two eye
joints; a rigged GLB shows them through its own morph targets and bones, matched by name (RIGGED below,
overridable per model with the profile's "map").
"""
import math

# name: (lo, hi, rest)
CHANNELS = {
    "head_yaw": (-0.8, 0.8, 0.0), "head_pitch": (-0.5, 0.5, 0.0), "head_roll": (-0.4, 0.4, 0.0),
    "gaze_yaw": (-0.6, 0.6, 0.0), "gaze_pitch": (-0.5, 0.5, 0.0),
    "blink_L": (0, 1, 0.0), "blink_R": (0, 1, 0.0), "squint": (0, 1, 0.0), "wide": (0, 1, 0.0),
    "brow_up_L": (0, 1, 0.0), "brow_up_R": (0, 1, 0.0), "brow_down": (0, 1, 0.0),
    "jaw": (0, 1, 0.0), "lips_part": (0, 1, 0.0), "mouth_close": (0, 1, 0.0),
    "smile_L": (0, 1, 0.0), "smile_R": (0, 1, 0.0), "frown_L": (0, 1, 0.0), "frown_R": (0, 1, 0.0),
    "pucker": (0, 1, 0.0), "funnel": (0, 1, 0.0),
    # finer lip shapes (ARKit-style rigs have them; other models ignore them)
    "press": (0, 1, 0.0), "roll_lower": (0, 1, 0.0), "shrug_lower": (0, 1, 0.0),
    "stretch_L": (0, 1, 0.0), "stretch_R": (0, 1, 0.0), "upper_up_L": (0, 1, 0.0), "upper_up_R": (0, 1, 0.0),
}

# one name that sets several channels
GROUPS = {"blink": ("blink_L", "blink_R"), "smile": ("smile_L", "smile_R"), "frown": ("frown_L", "frown_R"),
          "brow_up": ("brow_up_L", "brow_up_R"), "stretch": ("stretch_L", "stretch_R"),
          "upper_up": ("upper_up_L", "upper_up_R")}

# Speech: 14 visemes. A viseme channel adds its recipe (channel: amount) times its weight.
VISEMES = {
    "SIL": {}, "MBP": {"mouth_close": 0.3, "press": 0.5},
    "FV": {"jaw": 0.10, "frown_L": 0.2, "frown_R": 0.2},
    "TH": {"jaw": 0.18, "smile_L": 0.15, "smile_R": 0.15}, "TDNL": {"jaw": 0.14, "smile_L": 0.15, "smile_R": 0.15},
    "SZ": {"jaw": 0.08, "smile_L": 0.30, "smile_R": 0.30}, "SHCH": {"jaw": 0.14, "funnel": 0.65, "pucker": 0.30},
    "KGNG": {"jaw": 0.22, "smile_L": 0.10, "smile_R": 0.10}, "ER": {"jaw": 0.22, "funnel": 0.45, "pucker": 0.35},
    "UH": {"jaw": 0.24, "funnel": 0.10}, "AA": {"jaw": 0.52, "funnel": 0.15},
    "EE": {"jaw": 0.26, "smile_L": 0.80, "smile_R": 0.80}, "OO": {"jaw": 0.18, "pucker": 0.95, "funnel": 0.25},
    "OH": {"jaw": 0.42, "funnel": 0.70},
}
# The same visemes for rigs with the full ARKit lip set (mouthPress, mouthRollLower, mouthStretch...): the
# dashboard's "arkit" recipes, where the lip shapes carry the shaping and mouth_close is not used.
VISEMES_ARKIT = {
    "SIL": {}, "MBP": {"press": 0.45, "roll_lower": 0.20},
    "FV": {"jaw": 0.10, "roll_lower": 0.45, "shrug_lower": 0.55, "upper_up_L": 0.18, "upper_up_R": 0.18},
    "TH": {"jaw": 0.18, "upper_up_L": 0.10, "upper_up_R": 0.10},
    "TDNL": {"jaw": 0.14, "upper_up_L": 0.12, "upper_up_R": 0.12},
    "SZ": {"jaw": 0.08, "stretch_L": 0.30, "stretch_R": 0.30, "upper_up_L": 0.15, "upper_up_R": 0.15},
    "SHCH": {"jaw": 0.14, "funnel": 0.55, "pucker": 0.25, "upper_up_L": 0.15, "upper_up_R": 0.15},
    "KGNG": {"jaw": 0.22, "stretch_L": 0.10, "stretch_R": 0.10}, "ER": {"jaw": 0.22, "funnel": 0.45, "pucker": 0.35},
    "UH": {"jaw": 0.24, "stretch_L": 0.10, "stretch_R": 0.10},
    "AA": {"jaw": 0.52, "stretch_L": 0.15, "stretch_R": 0.15, "upper_up_L": 0.10, "upper_up_R": 0.10},
    "EE": {"jaw": 0.26, "smile_L": 0.42, "smile_R": 0.42, "stretch_L": 0.45, "stretch_R": 0.45},
    "OO": {"jaw": 0.18, "pucker": 0.85, "funnel": 0.35}, "OH": {"jaw": 0.42, "funnel": 0.72, "pucker": 0.30},
}
VISEME_SETS = {"default": VISEMES, "arkit": VISEMES_ARKIT}


def viseme_set(morph_names):
    """Which recipe set suits a model: "arkit" when it has the full ARKit lip shapes, else "default"."""
    return "arkit" if "mouthPressLeft" in set(morph_names) else "default"


for _v in VISEMES:
    CHANNELS["viseme_" + _v] = (0, 1, 0.0)

# Expressions: express(name, amount) eases the face channels to rest + amount x these.
EXPRESSIONS = {
    "neutral": {},
    "happy": {"smile_L": 0.7, "smile_R": 0.7, "brow_up_L": 0.2, "brow_up_R": 0.2, "squint": 0.2},
    "sad": {"frown_L": 0.6, "frown_R": 0.6, "brow_up_L": 0.45, "brow_up_R": 0.45, "blink_L": 0.15, "blink_R": 0.15},
    "surprised": {"brow_up_L": 0.9, "brow_up_R": 0.9, "wide": 0.8, "jaw": 0.3, "lips_part": 0.4},
    "angry": {"brow_down": 0.8, "frown_L": 0.4, "frown_R": 0.4, "squint": 0.35, "mouth_close": 0.0},
    "thinking": {"brow_down": 0.3, "brow_up_L": 0.3, "pucker": 0.2, "gaze_yaw": 0.2, "gaze_pitch": 0.15},
    "smirk": {"smile_L": 0.6, "brow_up_L": 0.3},
}
FACE_CHANNELS = [n for n in CHANNELS if not n.startswith(("head_", "gaze_", "viseme_"))]

# Raw heads (rig.py targets). Channels with no target here are not shown on a raw head.
RAW = {
    "blink_L": {"blink_L": 1}, "blink_R": {"blink_R": 1},
    "brow_up_L": {"brow_up_L": 1}, "brow_up_R": {"brow_up_R": 1}, "brow_down": {"brow_down": 1},
    "jaw": {"jaw_open": 1}, "lips_part": {"lips_part": 1},
    "smile_L": {"smile_L": 1}, "smile_R": {"smile_R": 1}, "frown_L": {"frown_L": 1}, "frown_R": {"frown_R": 1},
    "pucker": {"pucker": 1}, "funnel": {"pucker": 0.6},
    "mouth_close": {"mouth_close": 1}, "press": {"press": 1},
}

# Rigged GLBs: per channel, candidate morph recipes tried in order; the first whose names all exist is used.
RIGGED = {
    "blink_L": [{"eyeBlinkLeft": 1}, {"eyeBlink_L": 1}], "blink_R": [{"eyeBlinkRight": 1}, {"eyeBlink_R": 1}],
    "squint": [{"eyeSquintLeft": 1, "eyeSquintRight": 1}, {"eyeSquint": 1}],
    "wide": [{"eyeWideLeft": 1, "eyeWideRight": 1}, {"eyeWide": 1}],
    "brow_up_L": [{"browOuterUpLeft": 1, "browInnerUp": 0.5}, {"browInnerUp": 0.5}],
    "brow_up_R": [{"browOuterUpRight": 1, "browInnerUp": 0.5}, {"browInnerUp": 0.5}],
    "brow_down": [{"browDownLeft": 1, "browDownRight": 1}, {"browDown": 1}],
    "jaw": [{"jawOpen": 1}], "lips_part": [{"jawOpen": 0.15}], "mouth_close": [{"mouthClose": 1}],
    "smile_L": [{"mouthSmileLeft": 1}, {"mouthSmile": 0.5}], "smile_R": [{"mouthSmileRight": 1}, {"mouthSmile": 0.5}],
    "frown_L": [{"mouthFrownLeft": 1}, {"mouthFrown": 0.5}], "frown_R": [{"mouthFrownRight": 1}, {"mouthFrown": 0.5}],
    "pucker": [{"mouthPucker": 1}], "funnel": [{"mouthFunnel": 1}, {"mouthPucker": 0.6}],
    "press": [{"mouthPressLeft": 1, "mouthPressRight": 1}], "roll_lower": [{"mouthRollLower": 1}],
    "shrug_lower": [{"mouthShrugLower": 1}],
    "stretch_L": [{"mouthStretchLeft": 1}], "stretch_R": [{"mouthStretchRight": 1}],
    "upper_up_L": [{"mouthUpperUpLeft": 1}, {"mouthUpperUp": 0.5}],
    "upper_up_R": [{"mouthUpperUpRight": 1}, {"mouthUpperUp": 0.5}],
    # gaze on rigged heads: ARKit look shapes, signed by direction (handled in Face)
}
LOOK = {"right": ("eyeLookOutRight", "eyeLookInLeft"), "left": ("eyeLookInRight", "eyeLookOutLeft"),
        "up": ("eyeLookUpRight", "eyeLookUpLeft"), "down": ("eyeLookDownRight", "eyeLookDownLeft")}

# Incoming morph names (the dashboard's pose dict, ARKit style) -> channels, for raw heads.
ALIASES = {
    "jawOpen": {"jaw": 1}, "mouthClose": {"mouth_close": 1},
    "eyeBlinkLeft": {"blink_L": 1}, "eyeBlinkRight": {"blink_R": 1},
    "eyeSquint": {"squint": 1}, "eyeWide": {"wide": 1},
    "mouthSmile": {"smile_L": 1, "smile_R": 1}, "mouthSmileLeft": {"smile_L": 1}, "mouthSmileRight": {"smile_R": 1},
    "mouthFrown": {"frown_L": 1, "frown_R": 1}, "mouthFrownLeft": {"frown_L": 1}, "mouthFrownRight": {"frown_R": 1},
    "mouthPucker": {"pucker": 1}, "mouthFunnel": {"funnel": 1},
    "browInnerUp": {"brow_up_L": 1, "brow_up_R": 1}, "browOuterUpLeft": {"brow_up_L": 1},
    "browOuterUpRight": {"brow_up_R": 1}, "browDown": {"brow_down": 1},
    "browDownLeft": {"brow_down": 0.5}, "browDownRight": {"brow_down": 0.5},
    "mouthPressLeft": {"press": 0.5}, "mouthPressRight": {"press": 0.5}, "mouthRollLower": {"roll_lower": 1},
    "mouthShrugLower": {"shrug_lower": 1}, "mouthStretchLeft": {"stretch_L": 1}, "mouthStretchRight": {"stretch_R": 1},
    "mouthUpperUpLeft": {"upper_up_L": 1}, "mouthUpperUpRight": {"upper_up_R": 1},
    "mouthUpperUp": {"upper_up_L": 1, "upper_up_R": 1},
}


def clamp(name, v, limits=None):
    lo, hi, _ = CHANNELS[name]
    if limits and name in limits:
        lo, hi = limits[name]
    return min(hi, max(lo, float(v)))


def expand(values):
    """Group names (blink, smile...) -> their channels."""
    out = {}
    for k, v in values.items():
        for n in GROUPS.get(k, (k,)):
            out[n] = v
    return out


def resolve(values, gain=None, limits=None, visemes=None):
    """Channel values with the visemes folded in: each viseme adds its recipe (from the visemes set,
    default VISEMES) times its weight."""
    out = {n: values.get(n, CHANNELS[n][2]) for n in CHANNELS if not n.startswith("viseme_")}
    for v, recipe in (visemes or VISEMES).items():
        w = values.get("viseme_" + v, 0.0)
        if w:
            for n, a in recipe.items():
                out[n] += a * w
    if gain:
        for n, k in gain.items():
            if n in out:
                out[n] *= k
    out = {n: clamp(n, x, limits) for n, x in out.items()}
    out["mouth_close"] = min(out["mouth_close"], out["jaw"])     # lips never pushed through a shut jaw
    return out


def from_morphs(morphs):
    """An incoming morph dict (ARKit style names) -> channel values (summed)."""
    out = {}
    for name, w in morphs.items():
        for n, a in ALIASES.get(name, {}).items():
            out[n] = out.get(n, 0.0) + a * float(w)
    return out


def from_bones(bones):
    """Neck + Head bone turns (pitch, yaw, roll) -> head channels."""
    p = y = r = 0.0
    for b in ("Neck", "Head"):
        if b in bones:
            bp, by, br = bones[b]
            p, y, r = p + bp, y + by, r + br
    return {"head_pitch": p, "head_yaw": y, "head_roll": r}


def gaze_dir(yaw, pitch):
    return (math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch))
