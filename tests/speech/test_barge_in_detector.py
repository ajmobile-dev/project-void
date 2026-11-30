"""BargeInDetector and BargeIn with made-up sound and a fake player."""

import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_libs"))
from barge_in import BargeIn, BargeInDetector, cancels_its_own_echo, is_stop_word  # noqa: E402

RNG = np.random.default_rng(7)


def sound(db, n=1600):
    x = RNG.normal(size=n)
    return (x / np.sqrt(np.mean(x ** 2)) * 10 ** (db / 20)).astype(np.float32)


class Log:
    def __init__(self, speaking=True, speech=True, **k):
        self.events, self.speaking, self.speech = [], speaking, speech
        self.d = BargeInDetector(lambda: self.speaking, lambda: self.events.append("duck"), lambda: self.events.append("restore"),
                                 lambda: self.events.append("stop"), is_speech=lambda pcm: self.speech, **k)

    def play(self, *levels):
        for db in levels:
            self.d.window(sound(db))
        return self.events


# ------------------------------------------------------------------ the detector
def test_silence_and_echo_level_do_nothing():
    assert Log().play(*[-59] * 50, *[-48] * 50) == []       # -48.6: the loudest the Jabra's echo ever got


def test_talking_ducks_then_stops_once():
    assert Log().play(-59, -30, -30, -30, -30) == ["duck", "stop"]


def test_the_jabra_lets_the_voice_through_in_pieces():
    assert Log().play(-30, -55, -30, -55, -55) == ["duck", "stop"]


def test_a_cough_only_ducks():
    assert Log().play(-30, *[-59] * 6) == ["duck", "restore"]


def test_not_restored_too_early_and_ducked_again():
    assert Log().play(-30, *[-59] * 5) == ["duck"]
    assert Log().play(-30, *[-59] * 6, -30, *[-59] * 6) == ["duck", "restore", "duck", "restore"]


def test_a_second_sound_starts_the_wait_again():
    assert Log().play(-30, *[-59] * 5, -30, *[-59] * 5) == ["duck"]
    assert Log().play(-30, *[-59] * 5, -30, *[-59] * 6) == ["duck", "restore"]


def test_noise_that_is_not_speech_is_ignored():
    log = Log(speech=False)
    assert log.play(*[-20] * 20) == []


def test_a_loud_room_raises_the_bar():
    log = Log(speaking=False, speech=False)
    log.play(*[-40] * 60)
    log.speaking = log.speech = True
    assert log.play(*[-38] * 10) == [] and log.play(-25, -25) == ["duck", "stop"]


def test_a_monologue_before_the_reply_does_not_raise_the_bar():
    log = Log(speaking=False)
    log.play(*[-28] * 100)
    log.speaking = True
    assert log.play(-33, -33) == ["duck", "stop"]


def test_nothing_happens_while_void_is_silent_and_each_reply_starts_fresh():
    log = Log(speaking=False)
    assert log.play(-30, -30, -30) == []
    log.speaking = True
    assert log.play(-30, -30) == ["duck", "stop"]
    log.speaking = False
    log.play(-59)
    log.speaking = True
    assert log.play(-30, -30) == ["duck", "stop"] * 2


def test_words_said_just_before_a_reply_do_not_count_against_it():
    log = Log()
    log.play(-30)
    log.speaking = False
    log.play(-59)
    log.speaking = True
    assert log.play(-30, -59) == ["duck", "duck"]


def test_a_new_reply_without_a_pause_starts_fresh():
    log = Log(speaking=1)
    assert log.play(-30, -30) == ["duck", "stop"]
    log.speaking = 2
    assert log.play(-30, -30) == ["duck", "stop"] * 2


def test_feed_takes_blocks_of_any_size():
    log = Log()
    x = np.concatenate([sound(-30) for _ in range(4)])
    for i in range(0, len(x), 333):
        log.d.feed(x[i:i + 333].reshape(-1, 1))
    end = time.time() + 2
    while "stop" not in log.events and time.time() < end:
        time.sleep(0.01)
    log.d.close()
    assert log.events == ["duck", "stop"]


def test_a_bad_block_does_not_end_it():
    log = Log()
    log.d._is_speech = lambda pcm: 1 / 0
    log.d.feed(sound(-30))
    time.sleep(0.1)
    log.d._is_speech = lambda pcm: True
    for _ in range(3):
        log.d.feed(sound(-30))
    time.sleep(0.2)
    assert "stop" in log.events


def test_the_real_voice_detector_rejects_silence_and_accepts_loading():
    d = BargeInDetector(lambda: True, *[lambda: None] * 3)
    assert d._speechlike(np.zeros(1600, dtype=np.float32)) is False


# ------------------------------------------------------------------ words and devices
@pytest.mark.parametrize("text", ["Stop.", "stop!", "wait", "Wait a second.", "hold on", "Okay, hold on please", "shut up", "quiet",
                                  "Alba, stop talking.", "That's enough.", "never mind", "one second", "hang on a minute", "no, stop"])
def test_stop_words(text):
    assert is_stop_word(text)


@pytest.mark.parametrize("text", ["", "stop the music at nine", "wait, what did you say?", "hold on to your hat", "what time is it",
                                  "don't stop", "I can't wait", "how do I stop a leak", "go on", "enough about me, how are you"])
def test_not_stop_words(text):
    assert not is_stop_word(text)


J = "usb-0b0e_Jabra_SPEAK_410_USB_501AA55111ECx010900"


@pytest.mark.parametrize("source, sink, want", [
    (f"alsa_input.{J}-00.mono-fallback", f"alsa_output.{J}-00.analog-stereo", True),
    ("alsa_input.usb-046d_BRIO_300_2238CFA74818-02.mono-fallback", f"alsa_output.{J}-00.analog-stereo", False),
    ("alsa_input.pci-0000_00_1f.3.analog-stereo", "alsa_output.pci-0000_00_1f.3.analog-stereo", False),     # a laptop's own
    ("", "", False), (None, None, False), ("@DEFAULT_SOURCE@", "@DEFAULT_SINK@", False)])
def test_auto(source, sink, want):
    assert cancels_its_own_echo(source, sink) is want


# ------------------------------------------------------------------ the whole
class Player:
    def __init__(self):
        self.speaking, self.was_stopped, self.text, self.calls, self.replies = False, False, "", [], 0
        self._go = threading.Event()

    def duck(self): self.calls.append("duck")
    def restore(self): self.calls.append("restore")

    def stop(self):
        self.calls.append("stop")
        if self.speaking:
            self.was_stopped = True
            self.speaking = False
        self._go.set()
        return self.text

    def say(self, sentences, voice, on_sentence=None, on_audio=None):
        self._go.clear()
        self.replies += 1
        self.was_stopped, self.speaking = False, True
        self._go.wait(5)
        self.speaking = False
        return self.text


class Clock:
    now = 100.0
    def __call__(self): return self.now


def make(**k):
    p, sent, said, clock = Player(), [], [], Clock()
    b = BargeIn(p, lambda t: sent.append(t) or {"text": t}, said.append, clock=clock, is_speech=lambda pcm: True, **k)
    return b, p, sent, said, clock


def speaking(b, p):
    t = threading.Thread(target=b.speak, args=(lambda: iter(()), "alba"), daemon=True)
    t.start()
    end = time.time() + 2
    while not p.speaking and time.time() < end:
        time.sleep(0.005)
    return t


def talk_over(b, p):
    t = speaking(b, p)
    for _ in range(3):
        b.feed(sound(-30))
    t.join(2)
    assert not t.is_alive()


def test_talking_over_it_stops_and_the_broker_learns_what_was_spoken():
    b, p, sent, _, _ = make()
    p.text = "Hello there."
    talk_over(b, p)
    assert p.calls == ["duck", "stop"] and sent == ["Hello there."]


def test_a_reply_that_ends_by_itself_tells_nothing():
    b, p, sent, _, _ = make()
    t = speaking(b, p)
    p._go.set()
    t.join(2)
    assert sent == []


def test_stopped_before_the_broker_announced_the_turn():
    b, p, sent, _, _ = make()
    answers = [None, None, {"text": ""}]
    b.interrupt = lambda t: (sent.append(t), answers.pop(0))[1]
    talk_over(b, p)
    assert len(sent) == 3


def test_a_broker_that_never_answers_does_not_hang():
    b, p, _, _, _ = make()
    b.interrupt = lambda t: None
    start = time.time()
    talk_over(b, p)
    assert time.time() - start < 2


def test_a_stuck_speaker_tells_the_broker_nothing_was_heard():
    b, p, sent, _, _ = make()

    def say(*a):
        raise RuntimeError("the speaker stopped taking sound")
    p.say, p.spoken = say, lambda: ""
    with pytest.raises(RuntimeError, match="speaker"):
        b.speak(lambda: iter(()), "alba")
    assert sent == [""]


def test_a_broker_error_does_not_hide_the_reply():
    b, p, _, _, _ = make()

    def broken(t):
        raise RuntimeError("broker down")
    b.interrupt = broken
    talk_over(b, p)
    assert p.was_stopped


def test_stop_words_are_not_answered_only_after_an_interruption():
    b, p, _, _, clock = make()
    assert b.heard("Stop.") is False                        # nothing was talking: let the model answer
    talk_over(b, p)
    clock.now += 2
    assert b.heard("Stop.") is True and b.heard("what time is it") is False
    clock.now += 60
    assert b.heard("Stop.") is False


def test_a_transcript_stops_what_the_detector_missed():
    b, p, sent, _, _ = make()
    t = speaking(b, p)
    assert b.heard("what about tomorrow?") is False
    t.join(2)
    assert "stop" in p.calls and len(sent) == 1
    t = speaking(b, p)
    assert b.heard("hold on") is True
    t.join(2)


def test_false_alarms_turn_it_off_and_say_so():
    b, p, _, said, clock = make()
    for _ in range(3):
        talk_over(b, p)
        clock.now += 20                                     # nobody had said anything
    assert b.enabled and said == []
    t = speaking(b, p)                                      # the third is counted here
    assert not b.enabled and len(said) == 1 and "barge-in is off" in said[0]
    for _ in range(4):
        b.feed(sound(-30))
    time.sleep(0.1)
    assert p.speaking                                       # it can't be interrupted any more
    p._go.set()
    t.join(2)


def test_real_words_in_between_reset_the_count():
    b, p, _, said, clock = make()
    for _ in range(6):
        talk_over(b, p)
        clock.now += 20
        talk_over(b, p)
        clock.now += 1
        b.heard("hello")
        clock.now += 20
    assert b.enabled and said == []


def test_a_slow_transcript_is_not_a_false_alarm():
    b, p, _, said, clock = make()
    for _ in range(5):
        talk_over(b, p)
        clock.now += 9
        t = speaking(b, p)          # another reply starts before the words arrive
        p._go.set()
        t.join(2)
        assert b._false == 0
        b.heard("hello")
    assert b.enabled
