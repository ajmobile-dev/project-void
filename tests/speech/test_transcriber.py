"""SentenceIsolatedTranscriber's phrase logic, with a fake Whisper and no microphone."""

import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_libs"))
pytest.importorskip("pywhispercpp")
pytest.importorskip("RealtimeSTT")
import speech2textListener as s2t  # noqa: E402


class Seg:
    def __init__(self, text): self.text = text


class Whisper:
    heard = []
    def __init__(self, *a, **k): pass
    def transcribe(self, audio):
        self.heard.append(np.array(audio))
        return [Seg("hello")]


@pytest.fixture()
def make(monkeypatch):
    Whisper.heard = []
    monkeypatch.setattr(s2t, "Model", Whisper)
    made = []

    def build(**k):
        got = []
        t = s2t.SentenceIsolatedTranscriber("tiny.en", type("E", (), {"process": lambda self, text, audio: got.append(text)})(), **k)
        t.is_running.set()
        t.worker_thread = threading.Thread(target=t._transcription_worker, daemon=True)
        t.worker_thread.start()
        made.append(t)
        return t, got
    yield build
    for t in made:
        t.stop()


def feed(t, *values):
    for v in values:
        t._audio_callback(np.full((1600, 1), v, dtype=np.float32), 1600, None, None)
    t.audio_queue.join()
    time.sleep(0.05)


def test_defaults_are_unchanged(make):
    t, got = make()
    assert (t.silence_threshold, t.silence_duration_sec, t.silence_limit, t.preroll.maxlen) == (0.015, 3, 30, 0)
    feed(t, *[0.1] * 5, *[0.0] * 29)
    assert got == []
    feed(t, 0.0)
    assert got == ["hello"] and len(Whisper.heard[0]) == 35 * 1600


def test_a_shorter_wait(make):
    t, got = make(silence_duration_sec=1.2)
    feed(t, *[0.1] * 5, *[0.0] * 11)
    assert got == []
    feed(t, 0.0)
    assert got == ["hello"]


def test_a_pause_shorter_than_the_wait_keeps_one_phrase(make):
    t, got = make(silence_duration_sec=1.2)
    feed(t, *[0.1] * 5, *[0.0] * 10, *[0.1] * 5, *[0.0] * 12)
    assert got == ["hello"]


def test_the_sound_before_the_first_word_is_kept(make):
    t, _ = make(silence_duration_sec=0.5, preroll_sec=0.6)
    feed(t, *[0.001] * 4, *[0.009] * 6, *[0.1] * 5, *[0.0] * 5)
    a = Whisper.heard[0]
    assert len(a) == (6 + 5 + 5) * 1600 and np.allclose(a[:6 * 1600], 0.009)


def test_preroll_is_not_taken_twice_and_does_not_make_a_click_a_phrase(make):
    t, got = make(silence_duration_sec=0.5, preroll_sec=0.6)
    feed(t, *[0.009] * 6, *[0.1] * 5, *[0.0] * 5, *[0.1] * 5, *[0.0] * 5)
    assert len(Whisper.heard) == 2 and np.allclose(Whisper.heard[1][:1600], 0.1)
    t2, got2 = make(silence_duration_sec=0.2, preroll_sec=0.6)
    feed(t2, *[0.009] * 6, 0.1, 0.0, 0.0)
    assert got2 == []


def test_a_lower_threshold_hears_a_quiet_voice(make):
    t, got = make(silence_duration_sec=0.5)
    feed(t, *[0.01] * 6, *[0.0] * 5)
    assert got == []
    t, got = make(silence_duration_sec=0.5, silence_threshold=0.008)
    feed(t, *[0.01] * 6, *[0.0] * 5)
    assert got == ["hello"]


def test_every_block_reaches_the_listener_and_its_errors_do_not_stop_the_microphone(make, capfd):
    seen = []
    t, got = make(silence_duration_sec=0.5, on_block=seen.append)
    feed(t, *[0.1] * 5, *[0.0] * 5)
    assert len(seen) == 10 and got == ["hello"]
    t, got = make(silence_duration_sec=0.5, on_block=lambda b: 1 / 0)
    feed(t, *[0.1] * 5, *[0.0] * 5)
    assert got == ["hello"] and "[microphone] WARN" in capfd.readouterr().out
