"""SpeechPlayer with a fake sound card that plays in (scaled) real time, and a fake voice."""

import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_libs"))
from speech_player import SpeakerStalled, SpeechPlayer, words_spoken  # noqa: E402

RATE = 8000
PER_CHAR = 80           # samples per character: 10 ms


class Voice:
    sample_rate = RATE

    def __init__(self, delay=0.0):
        self.delay, self.closed, self.asked = delay, 0, []

    def stream(self, texts, voice, split_clauses=True):
        [text] = list(texts)
        self.asked.append(text)
        try:
            for _ in range(0, len(text), 5):
                time.sleep(self.delay)
                yield np.full(min(5, len(text)) * PER_CHAR, 0.5, dtype=np.float32)
        finally:
            self.closed += 1


class Card:
    """write() blocks as a sound card does: it holds `latency` seconds, then waits for room."""

    def __init__(self, latency=0.0, realtime=True, **k):
        self.latency, self.realtime = latency, realtime
        self.written, self.sound, self.events, self.free_at = 0, [], [], None

    def start(self): self.events.append("start")

    def write(self, x):
        now = time.monotonic()
        if self.realtime:
            self.free_at = max(self.free_at or now, now) + len(x) / RATE
            wait = self.free_at - now - self.latency
            if wait > 0:
                time.sleep(wait)
        self.written += len(x)
        self.sound.append(np.asarray(x).ravel())

    def stop(self): self.events.append("stop")
    def abort(self):
        self.events.append("abort")
        self.came_out = self.written - max(0.0, (self.free_at or 0) - time.monotonic()) * RATE
    def close(self): self.events.append("close")


def player(voice=None, **card):
    cards = []

    def open_stream(**k):
        cards.append(Card(**card))
        return cards[-1]
    p = SpeechPlayer(voice or Voice(), open_stream=open_stream)
    return p, cards


def in_thread(f, *a, **k):
    out = {}

    def run():
        try:
            out["value"] = f(*a, **k)
        except BaseException as e:
            out["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, out


S = ["One two three.", "Four five six seven.", "Eight nine ten."]


# ------------------------------------------------------------------ the clock
@pytest.mark.parametrize("fraction, want", [(0, ""), (-1, ""), (0.1, ""), (0.25, "One"), (0.5, "One two"), (0.99, "One two"),
                                            (1.0, "One two three."), (2.0, "One two three.")])
def test_words_spoken(fraction, want):
    assert words_spoken("One two three.", fraction) == want


def test_words_spoken_is_always_a_beginning():
    s = "a bb  ccc\ndddd eeeee, ffffff!"
    for i in range(101):
        got = words_spoken(s, i / 100).split()
        assert got == s.split()[:len(got)]


# ------------------------------------------------------------------ speaking
def test_everything_is_spoken_in_order():
    p, cards = player(realtime=False)
    seen, heard = [], []
    assert p.say(lambda: iter(S), "alba", seen.append, heard.append) == " ".join(S)
    assert seen == S and p.spoken() == " ".join(S) and not p.speaking
    assert sum(len(h) for h in heard) == cards[0].written and cards[0].events == ["start", "stop", "close"]


@pytest.mark.parametrize("latency", [0.0, 0.15])
@pytest.mark.parametrize("at", [0.1, 0.3, 0.45])
def test_stop_is_quick_and_the_text_matches_what_was_heard(at, latency):
    p, cards = player(latency=latency)
    started = threading.Event()
    t, out = in_thread(p.say, lambda: iter(S), "alba", lambda s: started.set())
    assert started.wait(2)
    time.sleep(at)
    begin = time.monotonic()
    spoken = p.stop()
    assert time.monotonic() - begin < 0.25
    t.join(2)
    assert not t.is_alive() and out["value"] == spoken
    assert cards[0].events[-2:] == ["abort", "close"]
    assert " ".join(S).startswith(spoken)
    heard = cards[0].came_out / PER_CHAR                    # characters that physically came out
    assert -8 <= heard - len(spoken) <= 12                                  # a word and the pause after it


def test_stop_before_any_sound():
    p, cards = player(Voice(delay=0.5))
    t, out = in_thread(p.say, lambda: iter(S), "alba")
    time.sleep(0.1)
    assert p.stop() == ""
    t.join(1)
    assert out["value"] == "" and cards == []


def test_stop_while_the_model_is_still_thinking():
    p, _ = player()
    release = threading.Event()

    def slow():
        release.wait(10)
        yield "Too late."
    t, out = in_thread(p.say, slow, "alba")
    time.sleep(0.1)
    begin = time.monotonic()
    assert p.stop() == ""
    t.join(1)
    assert not t.is_alive() and time.monotonic() - begin < 0.5
    release.set()
    assert p.say(lambda: iter(["Next."]), "alba") == "Next."                # the old reply can't leak into the new one


def test_a_late_sentence_of_a_stopped_reply_is_never_spoken():
    v = Voice()
    p, cards = player(v)
    release = threading.Event()

    def reply():
        yield "First."
        release.wait(5)
        yield "Ghost."
    t, _ = in_thread(p.say, reply, "alba")
    time.sleep(0.15)
    p.stop()
    t.join(1)
    release.set()
    time.sleep(0.1)
    assert p.say(lambda: iter(["Second."]), "alba") == "Second." and "Ghost." not in v.asked


def test_the_reply_is_closed_when_stopped():
    closed = threading.Event()

    class Reply:                            # not a generator: nothing closes it but close()
        def __iter__(self): return iter(S * 50)
        def close(self): closed.set()
    p, _ = player()
    t, _ = in_thread(p.say, Reply, "alba")
    time.sleep(0.1)
    p.stop()
    assert closed.wait(2)
    t.join(1)


def test_stop_when_idle_is_harmless():
    p, _ = player(realtime=False)
    assert p.stop() == ""
    p.say(lambda: iter(["Hi."]), "alba")
    assert p.stop() == "Hi."


def test_a_sentence_still_being_synthesized_is_not_counted_as_spoken():
    text = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"
    p, _ = player(Voice(delay=0.06))        # slower than it plays: all that exists has already sounded
    t, _ = in_thread(p.say, lambda: iter([text]), "alba")
    time.sleep(0.5)
    spoken = p.stop()
    t.join(1)
    assert text.startswith(spoken) and len(spoken) < len(text) * 0.7


def test_two_stops_agree():
    p, _ = player()
    t, out = in_thread(p.say, lambda: iter(S), "alba")
    time.sleep(0.25)
    a = p.stop()
    t.join(1)
    assert p.stop() == a == out["value"]


# ------------------------------------------------------------------ volume
def test_duck_and_restore_without_clicks():
    p, cards = player()
    t, _ = in_thread(p.say, lambda: iter(["x" * 120]), "alba")
    time.sleep(0.3)
    p.duck()
    time.sleep(0.3)
    p.restore()
    t.join(3)
    s = np.concatenate(cards[0].sound)
    assert s.max() == pytest.approx(0.5) and s.min() == pytest.approx(0.1, abs=0.01)
    assert np.abs(np.diff(s)).max() < 0.01 and s[-1] == pytest.approx(0.5)


def test_a_new_reply_starts_at_full_volume():
    p, cards = player(realtime=False)
    p.duck()
    p.say(lambda: iter(["Hello."]), "alba")
    s = np.concatenate(cards[0].sound)
    assert s.min() == s.max() == pytest.approx(0.5)


# ------------------------------------------------------------------ trouble
def test_an_error_in_the_reply_is_raised_after_what_was_said():
    def broken():
        yield "Before."
        raise RuntimeError("[InferenceFailed] boom")
    p, cards = player(realtime=False)
    with pytest.raises(RuntimeError, match="boom"):
        p.say(broken, "alba")
    assert p.spoken() == "Before." and cards[0].written == len("Before.") // 5 * 5 * PER_CHAR + 5 * PER_CHAR


def test_a_sound_card_error_frees_the_player():
    class Bad(Card):
        def write(self, x): raise OSError("device unplugged")
    p = SpeechPlayer(Voice(), open_stream=lambda **k: Bad())
    with pytest.raises(OSError):
        p.say(lambda: iter(S), "alba")
    assert not p.speaking
    p._open = lambda **k: Card(realtime=False)
    assert p.say(lambda: iter(["Back."]), "alba") == "Back."


class Stuck(Card):
    """A sound card that takes a few blocks and then never returns, whatever is called."""

    def __init__(self, after=3, where="write", **k):
        super().__init__(**k)
        self.after, self.where, self.forever = after, where, threading.Event()

    def write(self, x):
        self.after -= 1
        if self.where == "write" and self.after < 0:
            self.forever.wait(30)
            return
        super().write(x)

    def start(self):
        if self.where == "start":
            self.forever.wait(30)
        super().start()

    def abort(self):
        if self.where == "abort":
            self.forever.wait(30)
        super().abort()


@pytest.mark.parametrize("where", ["write", "start"])
def test_a_stuck_speaker_is_reported_and_the_next_reply_works(where, monkeypatch):
    monkeypatch.setattr("speech_player.STALL_S", 0.5)
    stuck, good = Stuck(where=where, latency=0.06), Card(realtime=False)
    cards = [stuck, good]
    p = SpeechPlayer(Voice(), open_stream=lambda **k: cards.pop(0))
    begin = time.monotonic()
    with pytest.raises(SpeakerStalled):
        p.say(lambda: iter(S), "alba")
    assert time.monotonic() - begin < 1.5 and not p.speaking and not p.was_stopped
    assert p.spoken() == ""                                     # it never really sounded
    assert p.say(lambda: iter(["Back."]), "alba") == "Back."
    stuck.forever.set()                                         # the old card wakes up: it must not disturb anything
    time.sleep(0.2)
    assert p.spoken() == "Back."


@pytest.mark.parametrize("where", ["write", "start", "abort"])
def test_stop_works_on_a_stuck_speaker(where):
    stuck = Stuck(where=where)
    p = SpeechPlayer(Voice(), open_stream=lambda **k: stuck)
    t, out = in_thread(p.say, lambda: iter(S), "alba")
    time.sleep(0.4)
    begin = time.monotonic()
    p.stop()
    t.join(2)
    assert not t.is_alive() and time.monotonic() - begin < 1.0 and p.was_stopped and "error" not in out
    stuck.forever.set()


def test_a_slow_but_living_speaker_is_not_stuck(monkeypatch):
    monkeypatch.setattr("speech_player.STALL_S", 0.3)
    p, _ = player(latency=0.0)
    assert p.say(lambda: iter(S), "alba") == " ".join(S)


def test_a_long_silence_from_the_model_is_not_a_stuck_speaker(monkeypatch):
    monkeypatch.setattr("speech_player.STALL_S", 0.3)

    def reply():
        yield "One."
        time.sleep(0.8)
        yield "Two."
    p, _ = player(realtime=False)
    assert p.say(reply, "alba") == "One. Two."


def test_the_card_is_asked_for_a_buffer_that_does_not_jam_the_jabra():
    asked = []

    def open_stream(**k):
        asked.append(k)
        return Card(realtime=False)
    SpeechPlayer(Voice(), open_stream=open_stream).say(lambda: iter(["Hi."]), "alba")
    assert asked[0]["latency"] >= 0.2 and asked[0]["samplerate"] == RATE


def test_a_broken_screen_callback_does_not_silence_the_voice():
    p, _ = player(realtime=False)
    assert p.say(lambda: iter(S), "alba", lambda s: 1 / 0, lambda a: 1 / 0) == " ".join(S)


def test_empty_and_blank_sentences():
    p, cards = player(realtime=False)
    assert p.say(lambda: iter(["", "  ", "Hi."]), "alba") == "Hi."
    assert p.say(lambda: iter([]), "alba") == "" and len(cards) == 1


def test_the_reply_is_read_as_fast_as_it_is_written():
    read = []

    def reply():
        for s in ["y" * 60] * 5:
            read.append(s)
            yield s
    p, _ = player(Voice(delay=0.2))         # a voice much slower than the model
    t, _ = in_thread(p.say, reply, "alba")
    time.sleep(0.3)
    assert len(read) == 5
    p.stop()
    t.join(1)


def test_synthesis_does_not_run_away():
    p, cards = player()
    v = p.tts
    t, _ = in_thread(p.say, lambda: iter(["y" * 500] * 100), "alba")
    time.sleep(0.5)
    assert len(v.asked) < 12
    p.stop()
    t.join(2)


def test_starving_then_stopping_counts_what_came_out():
    release = threading.Event()

    def reply():
        yield "One two three."
        release.wait(3)
        yield "Four."
    p, _ = player(latency=0.1)
    t, out = in_thread(p.say, reply, "alba")
    time.sleep(0.7)                         # the sentence is over, the model is still thinking
    assert p.stop() == "One two three."
    release.set()
    t.join(2)
