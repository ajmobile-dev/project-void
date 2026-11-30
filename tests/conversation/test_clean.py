import pytest
from conftest import FakeGateway, text_of

from conversation.clean import without_event_lines
from conversation.model import SessionConfig, TimelineEntry
from conversation.registry import SessionRegistry
from conversation.store import InMemoryConversationStore


@pytest.mark.parametrize("text, want", [
    ("[now 2026-11-30 04:45 EST]\n\nSo you want me to stop?", "So you want me to stop?"),
    ("[Andy 04:43:35] hello there", "hello there"), ("Sure. [interrupted]", "Sure."),
    ("[perception camera 04:51:02] Andy is here.", "Andy is here."), ("a [1] citation and [x] stay", "a [1] citation and [x] stay"),
    ("my list[0] and [nowhere] stay", "my list[0] and [nowhere] stay"), ("[now 2026-11-30 04:45 EST]", ""), ("", ""), ("plain", "plain")])
def test_event_lines_are_removed(text, want):
    assert without_event_lines(text) == want


def make(reply):
    gw = FakeGateway(reply=reply)
    s, _ = SessionRegistry(InMemoryConversationStore(), gw, lambda p, c: SessionConfig(user_name="Andy")).open("default", "pc")
    return s, gw


def test_not_spoken_not_stored_and_an_interruption_still_matches():
    s, gw = make("[now 2026-11-30 04:45 EST] Hello there. How are you today?")
    ev = list(s.submit_text("hi", "Andy"))
    spoken = [e["text"] for e in ev if e["type"] == "sentence"]
    assert "now" not in " ".join(spoken) and " ".join(spoken) == s._entries[-1].text == "Hello there. How are you today?"
    assert s.interrupt(ev[0]["turn_id"], "Hello there.").meta["unspoken"] == "How are you today?"


def test_camera_and_old_entries_are_healed():
    s, gw = make("Fine.")
    gw.vision_reply = "[now 2026-11-30 04:51 EST]\n\nAndy is on the couch."
    assert "[now" not in s.submit_image(b"\xff\xd8\xff\xe0" + b"0" * 64)["entry"]["text"]
    s._append(TimelineEntry(session_id=s.session_id, kind="REPLY", modality="TEXT", actor="alba", text="[now 2026-11-30 04:45 EST] Old."))
    list(s.submit_text("hi", "Andy"))
    old = [text_of(m) for m in gw.requests[-1]["messages"] if m["role"] == "assistant"]
    assert old == ["Old."]


@pytest.mark.parametrize("text, want", [
    ("Why are you here? [inter", "Why are you here?"), ("Fine.\n[now 2026-11-30 04:4", "Fine."), ("Sure. [notice", "Sure."),
    ("Hi. [Andy 12:0", "Hi."), ("[recalled from earlier in this conv", ""),
    ("take list[in", "take list[in"), ("see [x", "see [x"), ("[inter] and more", "[inter] and more")])
def test_an_unfinished_label_at_the_end_is_removed(text, want):
    assert without_event_lines(text) == want
