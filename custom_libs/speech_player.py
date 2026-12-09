"""
SpeechPlayer: speaks a reply and can be stopped in the middle (docs/architecture/2026-11-30-barge-in.md).

    player = SpeechPlayer(tts)
    spoken = player.say(lambda: conversation.sentences(...), "alba")     # blocks; what was actually spoken
    ...                                                                  # from another thread:
    player.duck(); player.restore(); spoken = player.stop()

It counts the samples the sound card has really played, sentence by sentence, so the spoken text is known to about a
word. No Qt, Pyro5 or microphone here.

Author: Luther (Claude, Claude Code), 2026-11-30.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Iterable, Optional

import numpy as np

BLOCK_S = 0.02              # one write; stop() is noticed within this
MAX_AHEAD_S = 30.0          # synthesized but not yet played
DUCK_GAIN = 0.2
STALL_S = 3.0               # a sound card that takes nothing for this long is stuck
GIVE_UP_S = 0.5             # after stop(), how long to wait for the card before leaving it behind
CHARS_PER_S = 15.0          # only until the sentence being spoken is fully synthesized


def words_spoken(sentence: str, fraction: float) -> str:
    """The words of `sentence` that are complete after this fraction of its sound (by length of text)."""
    if fraction >= 0.999:
        return " ".join(sentence.split())
    words = sentence.split()
    total = len(" ".join(words))
    out, at = [], 0
    for w in words:
        at += len(w)
        if total == 0 or at > max(0.0, fraction) * total + 1e-9:
            break
        out.append(w)
        at += 1
    return " ".join(out)


class _Part:
    """One sentence: its text, how many samples it has (final once complete) and how many were written."""

    def __init__(self, text: str):
        self.text, self.samples, self.complete, self.written = text, 0, False, 0


class SpeakerStalled(RuntimeError):
    """The sound card stopped taking sound (seen live on 2026-11-30: a wedged USB speakerphone)."""


class SpeechPlayer:
    def __init__(self, tts, sample_rate: Optional[int] = None, open_stream: Optional[Callable] = None,
                 latency: float = 0.2):
        """latency: seconds of sound the card holds. 0.08 jammed a sleeping Jabra SPEAK 410 every time (its playback
        stopped at the first buffer, 2026-11-30); 0.2 and 0.3 never did. stop() drops what it holds, so it stays quick."""
        self.tts = tts
        self.sample_rate = int(sample_rate or getattr(tts, "sample_rate", 24000))
        # on_part(text, pcm, t0): when set, each sentence waits until it is fully synthesized, then this is told its
        # whole sound (float32) and the time.monotonic() at which it starts to sound (an avatar lip-syncs to it).
        # Unset (the default, v6): nothing waits.
        self.on_part = None
        self._open, self._latency = open_stream, latency
        self._lock = threading.Lock()           # guards the state below
        self._turn = threading.Lock()           # one say() at a time
        self._stop: Optional[threading.Event] = None
        self._done: Optional[threading.Event] = None
        self._parts: list[_Part] = []
        self._hidden = 0                        # samples written but not yet out of the speaker
        self._gain = 1.0
        self._spoken = ""
        self.replies = 0                        # how many replies were begun: tells one from the next
        self.was_stopped = False                # did stop() end the last reply?

    # ------------------------------------------------------------------ from any thread
    @property
    def speaking(self) -> bool:
        with self._lock:
            return self._stop is not None and not self._stop.is_set()

    def duck(self, gain: float = DUCK_GAIN) -> None:
        self._gain = max(0.0, min(1.0, gain))

    def restore(self) -> None:
        self._gain = 1.0

    def stop(self, timeout: float = 1.0) -> str:
        """Silence now. Returns what was spoken. Harmless when nothing is playing (the last reply's text)."""
        with self._lock:
            stop, done = self._stop, self._done
        if stop is not None:
            stop.set()
            done.wait(timeout)
        return self.spoken()

    def spoken(self) -> str:
        """What has come out of the speaker so far in this reply, or in the last one."""
        with self._lock:
            if self._stop is None:
                return self._spoken
            return self._spoken_locked()

    def _spoken_locked(self) -> str:
        out, hidden = [], self._hidden
        played = [p.written for p in self._parts]
        for i in range(len(played) - 1, -1, -1):        # what is still in the sound card is the end of what was written
            cut = min(hidden, played[i])
            played[i] -= cut
            hidden -= cut
        for p, n in zip(self._parts, played):
            total = p.samples if p.complete else max(p.samples, int(len(p.text) / CHARS_PER_S * self.sample_rate))
            text = words_spoken(p.text, n / total) if total else ""
            if text:
                out.append(text)
        return " ".join(out)

    # ------------------------------------------------------------------ speaking
    def say(self, sentences: Callable[[], Iterable[str]], voice: str,
            on_sentence: Optional[Callable[[str], None]] = None,
            on_audio: Optional[Callable[[np.ndarray], None]] = None) -> str:
        """Speaks until the reply ends or stop(). Returns what was spoken. `sentences` is called and read in one
        worker thread (Pyro5 proxies belong to the thread that uses them) and closed there. An error in the reply
        is raised after what came before it was spoken; an error after stop() is not an error. A sound card that gets
        stuck raises SpeakerStalled; it is left behind in its own thread, so neither say() nor stop() can hang on it.
        on_sentence(text): as a sentence begins to sound. on_audio(samples): what is being played, for meters."""
        with self._turn:
            stop, done, q = threading.Event(), threading.Event(), queue.Queue()
            errors: list[BaseException] = []
            ahead = threading.Semaphore(int(MAX_AHEAD_S / BLOCK_S))
            with self._lock:
                self._stop, self._done, self._parts, self._hidden, self._gain = stop, done, [], 0, 1.0
                self.replies += 1
            texts: "queue.Queue[Optional[str]]" = queue.Queue()
            workers = [threading.Thread(target=self._read, args=(sentences, texts, stop, errors), name="speech-reader", daemon=True),
                       threading.Thread(target=self._synthesize, args=(texts, voice, q, ahead, stop, errors),
                                        name="speech-synthesis", daemon=True)]
            for w in workers:
                w.start()
            stalled = False
            try:
                stalled = self._watch_card(q, ahead, stop, on_sentence, on_audio)
            finally:
                with self._lock:
                    self.was_stopped = stopped = stop.is_set() and not stalled
                    self._spoken = spoken = self._spoken_locked()
                    self._stop = None
                stop.set()
                done.set()
            if stalled:
                raise SpeakerStalled("the speaker stopped taking sound")
            if not stopped:
                for w in workers:
                    w.join()
                if errors:
                    raise errors[0]
            return spoken

    def _watch_card(self, q, ahead, stop, on_sentence, on_audio) -> bool:
        """Plays in a thread of its own, because a blocked write can't be interrupted. True if the card got stuck."""
        busy: list[Optional[float]] = [None]        # since when a call into the sound card has been running
        failed: list[BaseException] = []

        def run():
            try:
                self._play(q, ahead, stop, on_sentence, on_audio, busy)
            except BaseException as e:
                failed.append(e)

        card = threading.Thread(target=run, name="speech-card", daemon=True)
        card.start()
        stopped_at = None
        while card.is_alive():
            card.join(0.05)
            now, since = time.monotonic(), busy[0]
            if stop.is_set():
                stopped_at = stopped_at or now
                if now - stopped_at > GIVE_UP_S:
                    return False
            elif since is not None and now - since > STALL_S:
                return True
        if failed and not stop.is_set():
            raise failed[0]
        return False

    def _read(self, sentences, texts, stop, errors) -> None:
        """Reads the reply as fast as the model writes it. Pyro5 streams are pulled: waiting for the voice here would
        hold the model's text back, and an interruption would lose what it hadn't been asked for yet."""
        reply = None
        try:
            reply = sentences()
            for sentence in reply:
                if stop.is_set():
                    break
                texts.put(str(sentence or "").strip())
        except BaseException as e:
            errors.append(e)
        finally:
            texts.put(None)
            if reply is not None and hasattr(reply, "close"):
                try:
                    reply.close()
                except Exception:
                    pass

    def _synthesize(self, texts, voice, q, ahead, stop, errors) -> None:
        size = max(1, int(self.sample_rate * BLOCK_S))
        try:
            while (text := texts.get()) is not None:
                if stop.is_set():
                    break
                if not text:
                    continue
                part = _Part(text)
                part.pcm = [] if self.on_part is not None else None
                with self._lock:
                    if stop.is_set():
                        break
                    self._parts.append(part)
                q.put((part, None))
                pcm = self.tts.stream(iter([text]), voice, split_clauses=False)
                try:
                    for chunk in pcm:
                        data = np.asarray(chunk, dtype=np.float32).ravel()
                        if part.pcm is not None:
                            part.pcm.append(data)
                        with self._lock:
                            part.samples += data.size
                        for i in range(0, data.size, size):
                            while not ahead.acquire(timeout=0.1):
                                if stop.is_set():
                                    return
                            q.put((part, data[i:i + size]))
                        if stop.is_set():
                            return
                finally:
                    if hasattr(pcm, "close"):
                        pcm.close()
                with self._lock:
                    part.complete = True
        except BaseException as e:
            errors.append(e)
        finally:
            q.put(None)

    def _stream(self):
        if self._open is not None:
            return self._open(samplerate=self.sample_rate, channels=1, dtype="float32", latency=self._latency)
        import sounddevice
        return sounddevice.OutputStream(samplerate=self.sample_rate, channels=1, dtype="float32", latency=self._latency)

    def _play(self, q, ahead, stop, on_sentence, on_audio, busy) -> None:
        def card(call, *a):                 # every call into the sound card, timed for _watch_card
            busy[0] = time.monotonic()
            try:
                return call(*a)
            finally:
                busy[0] = None

        def current() -> bool:              # (under the lock) a card left behind must not touch the next reply
            return self._stop is stop

        out, gain, announced = None, 1.0, None
        starved_at = 0.0
        try:
            while not stop.is_set():
                try:
                    item = q.get(timeout=BLOCK_S)
                except queue.Empty:
                    if out is not None:         # nothing new: what the card held is coming out
                        now = time.monotonic()
                        with self._lock:
                            if current():
                                self._hidden = max(0, self._hidden - int((now - starved_at) * self.sample_rate))
                        starved_at = now
                    continue
                if item is None:
                    if out is not None and not stop.is_set():
                        self._drain(out, stop)
                    return
                part, block = item
                if block is None:
                    continue
                ahead.release()
                if out is None:
                    out = card(self._stream)
                    card(out.start)
                if part is not announced:
                    announced = part
                    if part.pcm is not None and self.on_part is not None:
                        waited = time.monotonic()      # the whole sentence first (synthesis runs faster than speech)
                        while not part.complete and not stop.is_set() and time.monotonic() - waited < 20.0:
                            time.sleep(0.005)
                        if stop.is_set():
                            return
                        lag = float(getattr(out, "latency", 0.0) or 0.0)      # what the card holds plays first
                        try:
                            self.on_part(part.text, np.concatenate(part.pcm) if part.pcm else np.zeros(0, np.float32),
                                         time.monotonic() + lag)
                        except Exception as e:  # noqa: BLE001  the voice must not stop for the avatar
                            print(f"[speech] on_part failed: {e!r}", flush=True)
                    self._tell(on_sentence, part.text)
                target = self._gain
                if target == gain == 1.0:
                    sound = block
                else:                           # a ramp, so a change of volume doesn't click
                    sound = block * np.linspace(gain, target, block.size, dtype=np.float32)
                    gain = target
                card(out.write, sound.reshape(-1, 1))
                starved_at = time.monotonic()
                with self._lock:
                    if not current():
                        return
                    part.written += block.size
                    held = int(float(getattr(out, "latency", self._latency) or 0) * self.sample_rate)
                    self._hidden = min(held, sum(p.written for p in self._parts))
                self._tell(on_audio, sound)
        finally:
            if out is not None:
                card(out.abort if stop.is_set() else out.stop)
                card(out.close)

    def _drain(self, out, stop) -> None:
        """The end of the reply: let the card finish, but stay stoppable."""
        end = time.monotonic() + float(getattr(out, "latency", self._latency) or 0)
        while time.monotonic() < end and not stop.is_set():
            stop.wait(BLOCK_S)
            with self._lock:
                if self._stop is stop:
                    self._hidden = int(max(0.0, end - time.monotonic()) * self.sample_rate)
        with self._lock:
            if self._stop is stop and not stop.is_set():
                self._hidden = 0

    @staticmethod
    def _tell(callback, value) -> None:
        if callback is not None:
            try:
                callback(value)
            except Exception as e:      # the screen must never silence the voice
                print(f"[speech] WARN callback failed: {type(e).__name__}: {e}", flush=True)
