"""Face: one object that moves a head's face and pose through named channels, on raw or rigged GLBs.

    face = Face("head.glb")
    face.set("smile", 0.6)                       # groups: blink, smile, frown, brow_up
    face.set_many({"jaw": 0.3, "brow_up_L": 0.5})
    face.animate("head_yaw", 0.3, 0.8)           # channel, target, seconds
    face.blink()
    face.look_at((0.2, 0.1, 1.5))                # a point in model space, or (yaw, pitch), or None
    face.express("happy", 0.8)                   # channels.EXPRESSIONS
    face.speak({"text": "Hello."}, "hello.wav")  # descriptor + audio (path or bytes); see speech.py
    img = face.render(w, h)                      # QImage, or None when nothing changed / still loading

render(w, h, pose) also takes the dashboard's pose dict ({"bones", "morphs", "yaw", "pitch"}), so a Face can
stand in for the renderer the dashboard uses now: on a rigged GLB the pose passes straight through (the
channels add to it); on a raw head its morph and bone names are read as channels (channels.ALIASES).
"""
import math
import os
import random
import time

from . import channels as C
from . import profile as prof_io
from . import rig
from . import speech as S
from .renderer import HeadRenderer, log

BLINK_S = (0.075, 0.04, 0.16)       # close, hold, open (s)
AUTO_BLINK_S = (2.5, 4.5)           # gap between automatic blinks (s)
EXPRESSION_FADE_S = 0.25            # a speak() expression eases in and out over this


def _smooth(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


class Face:
    def __init__(self, path, low_mem=False, auto_blink=False, idle=False, keep_cpu=False):
        self.path = os.path.abspath(path)
        self.keep_cpu = keep_cpu                    # several heads share one GPU: suspend() frees this one's
        self.values = {n: rest for n, (_, _, rest) in C.CHANNELS.items()}
        self.morph_values = {}                      # set_morph(): the model's own targets, by name
        self.idle = idle                            # small head sway (and hair inertia when the model has it)
        self.listeners = []                         # callables(event dict): speech and word events
        self._utt = None                            # the utterance playing
        self._utt_queue = []                        # waiting (preparing, or queued behind the current one)
        self._speech = {}                           # speech channel values this frame
        self._lock = 0.0
        self._nod = 0.0
        self._word = -1
        self._expr, self._expr_k = {}, 0.0
        self._t0 = self._t_last = time.monotonic()
        self._bangs = self._bangs_vel = 0.0
        self._prev_turn = None
        self.profile, self.profile_saved = prof_io.load(self.path)
        self.auto_blink = auto_blink
        self.view_yaw = self.view_pitch = 0.0       # camera orbit (rad), not part of the face
        self.zoom = 1.0
        self.pan = (0.0, 0.0)                       # image shift with zoom (screen units, see the renderer)
        self.lid_band = False                       # raw heads: show the original lower-lid paint
        self.last_pose = None                       # what the renderer got last frame (the model's own names)
        self._anims = {}                            # channel -> (from, to, t0, seconds)
        self._blink_t0 = None
        self._blink_s = BLINK_S
        self._next_blink = time.monotonic() + random.uniform(*AUTO_BLINK_S)
        self._last_key = None
        self._map = None
        self.style = None
        self.r = HeadRenderer(self.path, low_mem)
        self.r.keep_cpu = keep_cpu

    # ------------------------------------------------------------------ state
    @property
    def kind(self):
        """"raw" or "rigged" once loaded, else None."""
        return self.r.kind

    @property
    def ready(self):
        return self.r._ready

    _ready = ready                                  # the dashboard reads renderer._ready

    @property
    def failed(self):
        return self.r.failed and not self._can_retry()

    @property
    def wire_supported(self):
        return self.r.wire_supported

    def close(self):
        self.r.close()

    def apply_style(self, folder):
        """Wear another head's maps (a folder from bin/extract_head_styles; None: the GLB's own). The mesh, rig
        and wireframe stay; only the textures change, on the GPU in place."""
        self.style = folder
        self.r.apply_style(folder)
        self._last_key = None

    def suspend(self):
        """Free this head's GPU memory (needs keep_cpu); the next render() uploads it again, nothing rebuilt."""
        self.r.suspend()
        self._last_key = None

    def _can_retry(self):
        r = self.r
        return r.failed and not r.low_mem and getattr(r, "rig_error", None) is None and r._load_error is None

    # ------------------------------------------------------------------ channels
    def get(self, name):
        name = C.GROUPS.get(name, (name,))[0]
        return self.values[name]

    def set(self, name, value):
        """Set a channel (or a group: blink, smile, frown, brow_up). Stops a running animate() on it."""
        for n, v in C.expand({name: value}).items():
            if n not in C.CHANNELS:
                raise KeyError(f"unknown channel {n!r}")
            self._anims.pop(n, None)
            self.values[n] = C.clamp(n, v, self.profile.get("limits"))

    def set_many(self, values):
        for k, v in values.items():
            self.set(k, v)

    def animate(self, name, target, seconds):
        """Move a channel (or group) to target over seconds, eased in and out."""
        now = time.monotonic()
        for n, v in C.expand({name: target}).items():
            if n not in C.CHANNELS:
                raise KeyError(f"unknown channel {n!r}")
            if seconds <= 0:
                self.set(n, v)
            else:
                self._anims[n] = (self.values[n], C.clamp(n, v, self.profile.get("limits")), now, float(seconds))

    def blink(self, seconds=None):
        """One blink of both eyes (about 0.28 s; seconds scales it)."""
        k = 1.0 if not seconds else seconds / sum(BLINK_S)
        self._blink_s = tuple(s * k for s in BLINK_S)
        self._blink_t0 = time.monotonic()

    def look_at(self, target, seconds=0.0):
        """Point the eyes: None (ahead), (yaw, pitch) in radians, or (x, y, z) in model space."""
        if target is None:
            yaw = pitch = 0.0
        elif len(target) == 2:
            yaw, pitch = target
        else:
            o = self._eye_origin()
            dx, dy, dz = (target[i] - o[i] for i in range(3))
            yaw, pitch = math.atan2(dx, dz), math.atan2(dy, math.hypot(dx, dz))
        g = self.profile["gaze"]
        yaw, pitch = max(-g["yaw"], min(g["yaw"], yaw)), max(-g["pitch"], min(g["pitch"], pitch))
        self.animate("gaze_yaw", yaw, seconds)
        self.animate("gaze_pitch", pitch, seconds)

    def _eye_origin(self):
        c = getattr(self.r, "eye_centres", {})
        if c:
            return [(c["R"][i] + c["L"][i]) / 2 for i in range(3)]
        m = self.r._model
        if m is not None:
            return [float(m.centre[0]), float(m.centre[1]), float(m.bounds_max[2])]
        return [0.0, 0.0, 0.0]

    def update(self, now=None):
        """Advance animations, blinks and speech (render() calls this)."""
        now = time.monotonic() if now is None else now
        dt = min(0.1, max(0.0, now - self._t_last))
        self._t_last = now
        self._update_speech(now, dt)
        self._update_bangs(now, dt)
        for n, (a, b, t0, s) in list(self._anims.items()):
            t = (now - t0) / s
            self.values[n] = a + (b - a) * _smooth(t)
            if t >= 1.0:
                del self._anims[n]
        if self.auto_blink and self._blink_t0 is None and now >= self._next_blink:
            self.blink()
            self._next_blink = now + random.uniform(*AUTO_BLINK_S)

    def _blink_value(self, now):
        if self._blink_t0 is None:
            return 0.0
        a, hold, b = self._blink_s
        t = now - self._blink_t0
        if t < a:
            return (t / a) ** 2
        if t < a + hold:
            return 1.0
        if t < a + hold + b:
            return 1 - ((t - a - hold) / b) ** 0.5
        self._blink_t0 = None
        return 0.0

    @property
    def busy(self):
        """An animation, blink or utterance is running."""
        return bool(self._anims) or self._blink_t0 is not None or self.speaking

    def express(self, name, amount=1.0, seconds=0.25):
        """Ease the face channels (not head or gaze, unless the expression sets gaze) to an expression
        from channels.EXPRESSIONS, scaled by amount. "neutral" returns them to rest."""
        if name not in C.EXPRESSIONS:
            raise KeyError(f"unknown expression {name!r} (have: {', '.join(C.EXPRESSIONS)})")
        e = C.EXPRESSIONS[name]
        for n in C.FACE_CHANNELS + [g for g in ("gaze_yaw", "gaze_pitch") if g in e]:
            self.animate(n, C.CHANNELS[n][2] + amount * e.get(n, 0.0), seconds)

    def reset(self, seconds=0.0):
        """Every channel and model morph back to rest (eased over seconds)."""
        for n, (_, _, rest) in C.CHANNELS.items():
            self.animate(n, rest, seconds)
        self.morph_values = {}

    def set_morph(self, name, value):
        """Drive one of the model's own morph targets by name (model-specific; see morph_names())."""
        if self.r._model is not None and name not in self.morph_names():
            raise KeyError(f"model has no morph target {name!r}")
        if value is None or abs(float(value)) < 1e-6:
            self.morph_values.pop(name, None)
        else:
            self.morph_values[name] = max(-1.0, min(1.0, float(value)))

    def morph_names(self):
        return list(getattr(self.r, "names", []) or [])

    # ------------------------------------------------------------------ speech
    def speak(self, descriptor=None, audio=None, text=None):
        """Lip-sync an utterance. descriptor: dict / JSON string / .json path (see speech.py); audio: a path
        or bytes (WAV, raw PCM, mp3, ogg, flac...), or None to run the descriptor's timing silently;
        text: shorthand for descriptor["text"]. Cuts off the current utterance unless descriptor
        "queue" is true. Returns the utterance id; progress arrives as events (listeners)."""
        u = S.Utterance(descriptor, audio, text)
        if not u.queue:
            self.stop_speaking()
        self._utt_queue.append(u)
        self._emit("speech_queued", id=u.id, duration=round(u.duration, 3))
        return u.id

    def stop_speaking(self):
        """Stop the current utterance and drop the queued ones."""
        for u in self._utt_queue:
            self._emit("speech_end", id=u.id, reason="stopped")
        self._utt_queue = []
        if self._utt is not None:
            self._utt.stop()
            self._end_utterance("stopped")

    @property
    def speaking(self):
        return self._utt is not None or bool(self._utt_queue)

    @property
    def caption(self):
        """(words, index of the word being spoken) while speaking, else None."""
        u = self._utt
        if u is None or not u.captions:
            return None
        return [w for _, _, w in u.captions], self._word

    def _emit(self, kind, **data):
        ev = {"type": kind, **data}
        for fn in list(self.listeners):
            try:
                fn(ev)
            except Exception as exc:  # noqa: BLE001  a broken listener must not stop the face
                log(f"event listener failed: {exc!r}")

    def _end_utterance(self, reason):
        u, self._utt = self._utt, None
        self._word = -1
        self._emit("speech_end", id=u.id, reason=reason, played=round(u.elapsed, 3),
                   mbp_closed=list(u.track.mbp_frames.values()) if u.track else [])

    def _update_speech(self, now, dt):
        if self._utt is None and self._utt_queue and self.r._model is not None:
            u = self._utt_queue[0]
            if u.failed:
                self._utt_queue.pop(0)
                log(f"speech {u.id}: {u.error!r}")
                self._emit("error", id=u.id, message=str(u.error))
                self._emit("speech_end", id=u.id, reason="error")
            elif u.ready:
                self._utt_queue.pop(0)
                self._utt = u
                self._expr = u.expression
                u.track.recipes = self.visemes
                u.start()
                log(f"speech {u.id}: {u.duration:.2f} s, timing from {u.source} (prepared in {u.prepare_s:.1f} s), "
                    f"audio {'on' if getattr(u.player, 'audio_ok', False) else 'off'}")
                self._emit("speech_start", id=u.id, duration=round(u.duration, 3), source=u.source,
                           audio=bool(getattr(u.player, "audio_ok", False)),
                           words=[{"start": round(a, 3), "end": round(b, 3), "word": w} for a, b, w in u.captions])
        u = self._utt
        if u is not None:
            t = u.elapsed
            self._speech = u.track.step(t, dt)
            self._lock = u.track.lock
            stress = u.track.stress_pulse(t)
            i = u.word_index(t)
            while self._word < i:
                self._word += 1
                a, b, w = u.captions[self._word]
                self._emit("word", id=u.id, index=self._word, word=w, start=round(a, 3), end=round(b, 3))
            if u.finished:
                self._end_utterance("done")
        else:
            k = math.exp(-dt / S.TAU_DECAY_S)        # lips relax after the voice ends
            self._speech = {n: v * k for n, v in self._speech.items() if v * k > 1e-4}
            self._lock *= k
            stress = 0.0
        self._nod += (stress - self._nod) * (1.0 - math.exp(-dt / S.NOD_TAU_S))
        goal = 1.0 if self._utt is not None else 0.0
        self._expr_k += max(-dt / EXPRESSION_FADE_S, min(dt / EXPRESSION_FADE_S, goal - self._expr_k))

    def _update_bangs(self, now, dt):
        """Hair inertia (models with a hairBangsSway target, idle on): a damped spring pushed opposite to
        how fast the head turns."""
        if not self.idle or "hairBangsSway" not in self.morph_names() or dt <= 0:
            return
        t = now - self._t0
        turn = self.view_yaw + self.values["head_yaw"] + 0.060 * math.sin(t * 0.43 + 1.1)
        vel = 0.0 if self._prev_turn is None else (turn - self._prev_turn) / dt
        self._prev_turn = turn
        target = max(-1.0, min(1.0, -vel * 1.2)) + 0.12 * math.sin(t * 0.7)
        omega, zeta = 7.0, 0.35
        self._bangs_vel += (-omega * omega * (self._bangs - target) - 2.0 * zeta * omega * self._bangs_vel) * dt
        self._bangs = max(-1.0, min(1.0, self._bangs + self._bangs_vel * dt))

    def supported(self):
        """Channel names this model can show (empty until loaded)."""
        r = self.r
        if r._model is None:
            return []
        out = ["head_yaw", "head_pitch", "head_roll"] + ["viseme_" + v for v in C.VISEMES]
        if r.kind == "raw":
            names = set(getattr(r, "names", []))
            out += [c for c, t in C.RAW.items() if set(t) <= names]
            if r.eye_centres:
                out += ["gaze_yaw", "gaze_pitch"]
        else:
            out += [c for c in self._rig_map()]
            if any(n in r.names for pair in C.LOOK.values() for n in pair):
                out += ["gaze_yaw", "gaze_pitch"]
        return out

    @property
    def visemes(self):
        """The viseme recipe set for this model: the profile's "visemes" ("default" or "arkit"), else picked
        from the model's morph names."""
        name = self.profile.get("visemes") or C.viseme_set(self.morph_names())
        return C.VISEME_SETS[name]

    # ------------------------------------------------------------------ pose for the renderer
    def _rig_map(self):
        """Rigged GLBs: channel -> {morph: weight}, from the profile's "map" or the first matching recipe."""
        if self._map is None and self.r._model is not None:
            names = set(self.r.names)
            m = {}
            for ch, recipes in C.RIGGED.items():
                for rec in recipes:
                    if set(rec) <= names:
                        m[ch] = rec
                        break
            m.update(self.profile.get("map") or {})
            self._map = m
        return self._map or {}

    def renderer_pose(self, pose=None):
        """Channels (+ an optional incoming pose) -> the renderer's pose dict for this model."""
        now = time.monotonic()
        vals = dict(self.values)
        b = self._blink_value(now)
        if b:
            vals["blink_L"], vals["blink_R"] = max(vals["blink_L"], b), max(vals["blink_R"], b)
        pose = pose or {}
        vy, vp = self.view_yaw + pose.get("yaw", 0.0), self.view_pitch + pose.get("pitch", 0.0)
        r = self.r
        if r._model is None:                        # still loading
            return {"bones": {}, "morphs": {}, "yaw": vy, "pitch": vp}
        if r.kind == "raw":
            for src in (C.from_morphs(pose.get("morphs", {})), C.from_bones(pose.get("bones", {}))):
                for n, v in src.items():
                    vals[n] = vals.get(n, 0.0) + v
        if self._speech or self._expr_k > 0:
            k = 1.0 - 0.7 * self._lock                # the sound being made owns the mouth
            for n in S.LOWER_FACE:
                vals[n] *= k
            for n, v in self._expr.items():
                vals[n] = vals.get(n, 0.0) + v * self._expr_k * (k if n in S.LOWER_FACE else 1.0)
            for n, v in self._speech.items():
                vals[n] = vals.get(n, 0.0) + v
        vals["head_pitch"] += S.NOD_PITCH * self._nod
        if self.idle:
            t = now - self._t0
            vals["head_pitch"] += 0.030 * math.sin(t * 0.9)
            vals["head_yaw"] += 0.060 * math.sin(t * 0.43 + 1.1)
            vals["head_roll"] += 0.025 * math.sin(t * 0.31 + 0.4)
        ch = C.resolve(vals, self.profile.get("gain"), self.profile.get("limits"), self.visemes)
        g = self.profile["gaze"]
        gaze = (max(-g["yaw"], min(g["yaw"], ch["gaze_yaw"])), max(-g["pitch"], min(g["pitch"], ch["gaze_pitch"])))
        if r.kind == "raw":
            w = {}
            for c, v in ch.items():
                for t, a in C.RAW.get(c, {}).items():
                    w[t] = w.get(t, 0.0) + a * v
            w = rig.drive(w)
            names = set(getattr(r, "names", []))
            w = {k: v for k, v in w.items() if k in names}
            for k, v in self.morph_values.items():
                w[k] = w.get(k, 0.0) + v
            r.roll = ch["head_roll"]
            r.gaze = {"R": gaze, "L": gaze}
            return {"bones": {}, "morphs": w, "yaw": vy + ch["head_yaw"], "pitch": vp + ch["head_pitch"]}
        # rigged: the GLB's own morphs and bones
        w = dict(pose.get("morphs", {}))
        for c, rec in self._rig_map().items():
            v = ch.get(c, 0.0)
            if v:
                for t, a in rec.items():
                    w[t] = w.get(t, 0.0) + a * v
        names = set(r.names)
        for d, val in (("left", gaze[0]), ("right", -gaze[0]), ("up", gaze[1]), ("down", -gaze[1])):
            if val > 0:
                for t in C.LOOK[d]:
                    if t in names:
                        w[t] = w.get(t, 0.0) + val / max(g["yaw"] if d in ("left", "right") else g["pitch"], 1e-6)
        for k, v in self.morph_values.items():
            w[k] = w.get(k, 0.0) + v
        if self.idle and "hairBangsSway" in names and "hairBangsSway" not in pose.get("morphs", {}):
            w["hairBangsSway"] = w.get("hairBangsSway", 0.0) + self._bangs
        w = {k: min(1.0, max(-1.0, v)) for k, v in w.items()}
        bones = {k: tuple(v) for k, v in pose.get("bones", {}).items()}
        hp, hy, hr = ch["head_pitch"], ch["head_yaw"], ch["head_roll"]
        joints = {r._model.node_names[j] for j in r._model.skin_joints}
        if "Head" in joints:
            n = self.profile["head"]["neck_share"] if "Neck" in joints else 0.0
            for bone, k in (("Neck", n), ("Head", 1.0 - n)):
                if k:
                    p0, y0, r0 = bones.get(bone, (0.0, 0.0, 0.0))
                    bones[bone] = (p0 + hp * k, y0 + hy * k, r0 + hr * k)
            r.roll = 0.0
        else:
            vy, vp = vy + hy, vp + hp
            r.roll = hr
        return {"bones": bones, "morphs": w, "yaw": vy, "pitch": vp}

    # ------------------------------------------------------------------ output
    def render(self, width, height, pose=None, mode="textured"):
        """A premultiplied QImage, or None (still loading, failed, or nothing changed since the last frame).
        pose: optional dashboard-style pose dict, added to the channels."""
        if self._can_retry():
            log("retrying with half-size maps (the GPU ran out of memory)")
            self.r = HeadRenderer(self.path, low_mem=True)
            self.r.keep_cpu = self.keep_cpu
            if self.style:
                self.r.apply_style(self.style)
            self._map = None
            return None
        self.update()
        rp = self.renderer_pose(pose)
        key = (width, height, mode, self.zoom, tuple(self.pan), self.lid_band, self.r.roll, repr(self.r.gaze), repr(rp))
        if pose is None and mode != "wire" and key == self._last_key and self.r._size == (width, height):
            return None
        self.r.zoom = self.zoom
        self.r.pan = tuple(self.pan)
        self.r.lid_band = self.lid_band
        img = self.r.render(width, height, pose=rp, mode=mode)
        if img is not None:
            self._last_key = key
            self.last_pose = rp
        return img

    def save_profile(self):
        """Write the profile (with a raw head's current eye curves) to <model>.profile.json beside the GLB."""
        if getattr(self.r, "curves", None) is not None:
            self.profile["eyes"] = self.r.curves
        prof_io.save(self.path, self.profile)
        self.profile_saved = True
