"""
Barge-in for a UI: hears that someone talks over Void, quiets and stops it, and tells the broker what was spoken
(docs/architecture/2026-11-30-barge-in.md). No Qt here.

  BargeInDetector   microphone blocks -> "someone is talking" (duck), "they go on" (stop)
  BargeIn           ties detector, SpeechPlayer and ConversationClient.interrupt together

It needs a microphone that doesn't hear the speaker: a speakerphone that cancels its own sound (the Jabra SPEAK 410
does, measured 2026-11-30) or a headset. cancels_its_own_echo() is the test for "auto".

Author: Luther (Claude, Claude Code), 2026-11-30.
"""

from __future__ import annotations

import queue
import re
import threading
import time
from collections import deque
from typing import Callable, Iterable, Optional

import numpy as np

WINDOW = 1600               # 100 ms at 16 kHz
FRAME = 320                 # 20 ms, for the voice detector

_STOP = re.compile(
    r"^(?:(?:ok|okay|hey|please|alba|void|no|just|wait|whoa|now|yo|alright|all right|that's enough)\s+)*"
    r"(?:stop(?: (?:it|talking|there|now|please))?|wait(?: (?:a )?(?:second|minute|moment|sec))?|hold on(?: (?:a )?(?:second|minute|moment|sec))?|"
    r"hang on(?: (?:a )?(?:second|minute|moment|sec))?|(?:be )?quiet|hush|shush|shut up|enough|pause|never ?mind|one (?:second|moment|sec)|that's enough)"
    r"(?:\s+(?:please|alba|void|now|thanks|thank you|okay|ok))*$", re.I)


def is_stop_word(text: str) -> bool:
    """'stop', 'wait a second', 'okay hold on please': only asks for silence. Not 'stop the music at nine'."""
    words = " ".join(re.sub(r"[^\w\s']", " ", str(text or "").lower().replace("’", "'")).split())
    return bool(_STOP.match(words))


def cancels_its_own_echo(source: str, sink: str) -> bool:
    """True when the default microphone and speaker (PulseAudio names) are one USB device."""
    def device(name: str) -> str:
        m = re.match(r"^alsa_(?:input|output)\.(usb-.+?)-\d+\.[^.]+$", str(name or ""))
        return m[1] if m else ""
    return bool(device(source)) and device(source) == device(sink)


class BargeInDetector:
    """
    feed() takes microphone blocks (float32, 16 kHz, any size) from any thread and returns at once. While
    `is_speaking()` (false, or something that differs from reply to reply), 100 ms windows that are loud enough and sound like speech count:
      one                                     -> on_duck()
      `need` of the last `of`                 -> on_stop(), once per reply
      none for restore_s after a duck         -> on_restore()
    Loud enough: above min_db and margin_db over the room (measured while Void is silent, without what people say).
    """

    def __init__(self, is_speaking: Callable[[], object], on_duck: Callable[[], None], on_restore: Callable[[], None],
                 on_stop: Callable[[], None], min_db: float = -42.0, margin_db: float = 10.0, need: int = 2, of: int = 3,
                 restore_s: float = 0.6, vad_mode: int = 2, vad_share: float = 0.4, is_speech: Optional[Callable] = None):
        self.is_speaking, self.on_duck, self.on_restore, self.on_stop = is_speaking, on_duck, on_restore, on_stop
        self.min_db, self.margin_db, self.need, self.restore_windows = min_db, margin_db, need, round(restore_s * 10)
        self.vad_share = vad_share
        if is_speech is None:
            import webrtcvad
            vad = webrtcvad.Vad(vad_mode)
            is_speech = lambda pcm: vad.is_speech(pcm, 16000)       # noqa: E731
        self._is_speech = is_speech
        self._recent: deque[bool] = deque(maxlen=of)
        self._room: deque[float] = deque(maxlen=100)                # 10 s of windows while not speaking
        self._rest = np.zeros(0, dtype=np.float32)
        self.level = -100.0         # of the last window, for the log
        self._ducked, self._stopped, self._quiet, self._reply = False, False, 0, None
        self._q: "queue.Queue[Optional[np.ndarray]]" = queue.Queue(200)
        self._thread = threading.Thread(target=self._run, name="barge-in", daemon=True)
        self._thread.start()

    def feed(self, block) -> None:
        try:
            self._q.put_nowait(np.array(block, dtype=np.float32).ravel())
        except queue.Full:
            pass            # 20 s behind: the microphone thread must never wait

    def close(self) -> None:
        self._q.put(None)
        self._thread.join(1)

    def threshold(self) -> float:
        room = float(np.percentile(self._room, 20)) if len(self._room) >= 10 else -100.0
        return max(self.min_db, room + self.margin_db)

    def _run(self) -> None:
        while (block := self._q.get()) is not None:
            try:
                data = np.concatenate([self._rest, block])
                for i in range(0, data.size - WINDOW + 1, WINDOW):
                    self.window(data[i:i + WINDOW])
                self._rest = data[data.size - data.size % WINDOW:]
            except Exception as e:      # one bad block must not end barge-in
                print(f"[barge-in] WARN {type(e).__name__}: {e}", flush=True)

    def window(self, w: np.ndarray) -> None:
        level = 20 * float(np.log10(max(float(np.sqrt(np.mean(np.square(w)))), 1e-9)))
        self.level = level
        speaking = self.is_speaking() or None
        if speaking is not None and speaking != self._reply:
            self._recent.clear()
            self._ducked = self._stopped = False
            self._quiet = 0
        self._reply = speaking
        if speaking is None:
            if not self._speechlike(w):         # what people say is not room noise
                self._room.append(level)
            return
        if self._stopped:
            return
        active = level >= self.threshold() and self._speechlike(w)
        self._recent.append(active)
        if active:
            self._quiet = 0
            if sum(self._recent) >= self.need:
                self._stopped = True
                self.on_stop()
            elif not self._ducked:
                self._ducked = True
                self.on_duck()
        elif self._ducked:
            self._quiet += 1
            if self._quiet >= self.restore_windows:
                self._ducked = False
                self.on_restore()

    def _speechlike(self, w: np.ndarray) -> bool:
        pcm = (np.clip(w, -1, 1) * 32767).astype(np.int16)
        frames = [pcm[i:i + FRAME].tobytes() for i in range(0, pcm.size - FRAME + 1, FRAME)]
        return sum(map(self._is_speech, frames)) >= self.vad_share * len(frames)


class BargeIn:
    """
        barge = BargeIn(player, conversation.interrupt, notify=print)
        microphone blocks -> barge.feed(block)
        spoken = barge.speak(lambda: conversation.sentences(...), "alba")       # in place of player.say
        if barge.heard(text): return            # every transcript first; True: it only asked for silence

    If it stops `max_false` times in a row and nobody turns out to have said anything, it switches itself off: the
    microphone hears the speaker, or the room is too loud.
    """

    def __init__(self, player, interrupt: Callable[[str], Optional[dict]], notify: Callable[[str], None] = print,
                 max_false: int = 3, heard_within: float = 10.0, clock: Callable[[], float] = time.monotonic, **detector):
        self.player, self.interrupt, self.notify, self.clock = player, interrupt, notify, clock
        self.max_false, self.heard_within = max_false, heard_within
        self.enabled = True
        self._lock = threading.Lock()
        self._unheard: Optional[float] = None       # when it last stopped without a transcript since
        self._stopped_at = float("-inf")
        self._false = 0
        self.detector = BargeInDetector(lambda: player.speaking and player.replies, self._on_duck, self._on_restore,
                                        self._on_stop, **detector)

    def feed(self, block) -> None:
        if self.enabled:
            self.detector.feed(block)

    def _log(self, what: str) -> None:
        print(f"[barge-in] {time.strftime('%H:%M:%S')} {what}: {self.detector.level:.0f} dBFS, bar {self.detector.threshold():.0f}",
              flush=True)

    def _on_duck(self) -> None:
        self._log("heard something")
        self.player.duck()

    def _on_restore(self) -> None:
        self._log("it was nothing")
        self.player.restore()

    def _on_stop(self) -> None:
        """Detector thread."""
        if not self.enabled or not self.player.speaking:
            return
        now = self.clock()
        with self._lock:
            self._count_false(now)
            if not self.enabled:
                return
            self._unheard = self._stopped_at = now
        self._log("stopped")
        self.player.stop()

    def _count_false(self, now: float) -> None:
        if self._unheard is not None and now - self._unheard > self.heard_within:
            self._unheard = None
            self._false += 1
            if self._false >= self.max_false:
                self.enabled = False
                self.player.restore()
                self.notify(f"barge-in is off: it stopped {self._false} times in a row and nobody had spoken. The microphone "
                            "may be hearing the speaker.")

    def speak(self, sentences: Callable[[], Iterable[str]], voice: str, on_sentence=None, on_audio=None) -> str:
        """player.say, and when it was stopped the broker learns what was spoken before this returns."""
        with self._lock:
            self._count_false(self.clock())
        try:
            spoken = self.player.say(sentences, voice, on_sentence, on_audio)
            stopped = self.player.was_stopped
        except Exception:                   # a stuck speaker: what wasn't heard was not said
            self._tell_broker(self.player.spoken())
            raise
        if stopped:
            self._tell_broker(spoken)
        return spoken

    def _tell_broker(self, spoken: str) -> None:
        try:
            for _ in range(15):             # stopped so early that the broker hadn't announced the turn yet
                if self.interrupt(spoken) is not None:
                    break
                time.sleep(0.05)
        except Exception as e:
            print(f"[barge-in] WARN the broker was not told what was spoken: {type(e).__name__}: {e}", flush=True)

    def heard(self, text: str) -> bool:
        """A transcript arrived: whoever spoke was real. Stops Void if it is still talking. True when the words only
        ask for silence and Void was talking, so there is nothing to answer."""
        now = self.clock()
        with self._lock:
            self._unheard, self._false = None, 0
        talking = self.enabled and self.player.speaking
        if talking:
            with self._lock:
                self._stopped_at = now
            self.player.stop()
        return is_stop_word(text) and (talking or now - self._stopped_at <= self.heard_within)
