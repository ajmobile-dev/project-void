"""The broker's sentence splitter around abbreviations, and the message layout audio_inference sends (2026-12-01)."""
import sys
from pathlib import Path

import numpy
import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "custom_libs"))


@pytest.fixture(scope="module")
def server_cls(tmp_path_factory):
    argv, sys.argv = sys.argv, ["x", "-c", "/dev/null", "-afl", str(tmp_path_factory.mktemp("afl"))]
    try:
        from gemma4_server import Gemma4Server
    finally:
        sys.argv = argv
    return Gemma4Server


def split(server_cls, text, step=3, min_chars=18):
    """Streams `text` a few characters at a time, as tokens arrive, and returns the sentences."""
    s = object.__new__(server_cls)
    tokens = (text[i:i + step] for i in range(0, len(text), step))
    return [t for kind, t in s._sentence_chunks(tokens, min_chars) if kind == "sentence"]


@pytest.mark.parametrize("step", [1, 3, 7, 1000])
def test_inc_and_st_end_sentences_before_a_sentence_start(server_cls, step):
    text = ("Dr. Smith is a professional at Acme Inc. He operates out of an office located on Main St. "
            "His work keeps things moving there.")
    assert split(server_cls, text, step) == [
        "Dr. Smith is a professional at Acme Inc.",
        "He operates out of an office located on Main St.",
        "His work keeps things moving there.",
    ]


@pytest.mark.parametrize("text", [
    "We met Dr. Jones at the clinic yesterday afternoon.",
    "Flights to St. Louis are cheaper on Tuesdays this month.",
    "He works for Acme Inc. Group, the parent company of three firms.",
    "Bring fruit, e.g. Apples or pears, to the picnic on Sunday.",
    "Mrs. Patel and Mr. Lee both said yes to the plan today.",
])
def test_titles_and_names_never_split(server_cls, text):
    for step in (1, 4, 1000):
        assert split(server_cls, text, step) == [text]


def test_ordinary_sentences_still_split(server_cls):
    assert split(server_cls, "The sky is very blue today. Birds are singing outside. Life is good.") == [
        "The sky is very blue today.", "Birds are singing outside.", "Life is good."]


def test_the_last_abbreviation_is_decided_with_all_the_text(server_cls):
    # the stream ends right after the word that follows "Inc.": still split
    assert split(server_cls, "The contract is with Globex Corp Inc. It", step=1000) == [
        "The contract is with Globex Corp Inc.", "It"]


def test_audio_inference_sends_a_guide_and_the_question_before_the_sound(server_cls, monkeypatch):
    s = object.__new__(server_cls)
    sent = {}
    monkeypatch.setattr(s, "_require_audio", lambda name: None, raising=False)
    monkeypatch.setattr(s, "_audio_data_uri", lambda *a: "data:audio/wav;base64,AAAA", raising=False)
    monkeypatch.setattr(s, "_chat_payload", lambda msgs, *a, **k: sent.setdefault("messages", msgs), raising=False)
    monkeypatch.setattr(s, "_complete", lambda payload: {"choices": [{"message": {"content": "banana"}}]}, raising=False)
    a = numpy.zeros(160, "float32")
    s.audio_inference("Transcribe this audio exactly.", a.tobytes(), 16000, "float32", a.shape)
    guide, user = sent["messages"]
    assert guide["role"] == "developer" and "audio" in guide["content"]
    assert [p["type"] for p in user["content"]] == ["text", "image_url"]      # the question first, then the sound
    assert user["content"][0]["text"] == "Transcribe this audio exactly."
