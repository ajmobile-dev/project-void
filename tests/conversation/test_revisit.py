"""Interrupted speech: kept, offered again in its own words, and was_revisited when it has really been said."""

import pytest
from conftest import FakeGateway, text_of

from conversation.model import SessionConfig
from conversation.registry import SessionRegistry
from conversation.revisit import asks_to_resume, share_said, was_said
from conversation.store import InMemoryConversationStore, JsonlConversationStore

FIRST = "I think the roof needs new shingles before winter. The north side leaks near the chimney and the flashing is rusted through."
SAID = "I think the roof needs new shingles before winter."
REST = "The north side leaks near the chimney and the flashing is rusted through."


# ------------------------------------------------------------------ was it said?
@pytest.mark.parametrize("reply, said", [
    (REST, True), ("No problem. I was saying: " + REST, True), (REST.upper().replace(".", "!"), True),
    ("As I said, the north side leaks near the chimney, and the flashing is rusted through, sadly.", True),
    ("The north side leaks near the chimney.", False),                                  # half of it
    ("The roof is bad and it will cost you a lot of money to fix.", False),
    ("rusted through is flashing the and chimney the near leaks side north the", False),  # same words, not said
    # every word, in order, but scattered: another sentence
    ("The old north wall and side door: it leaks when near or by the tall chimney pot and then the red flashing light is badly "
     "rusted or worn through.", False),
    ("", False), ("What roof?", False)])
def test_was_said(reply, said):
    assert was_said(REST, reply) is said


def test_short_rests_need_all_their_words():
    assert was_said("rusted through.", "It's rusted through, I'm afraid") and not was_said("rusted through", "it is rusted")
    assert share_said("", "anything") == 0.0


@pytest.mark.parametrize("text", ["I'm sorry, what were you saying before I cut you off?", "what were you about to say", "go on",
                                  "Please continue.", "you were saying?", "where were we", "sorry I interrupted you", "finish your thought",
                                  "Where was I... I mean, what were you telling me?", "Okay, you were saying?", "Keep going, please.", "Continue.",
                                  "Hold on, I interrupted you, what was the rest of it?", "Go on, I'm listening.", "So, go on.",
                                  "Sorry about that, please finish your thought.", "Wait, what were you about to tell me?",
                                  "My bad, I didn't mean to cut you off.", "Pick up where you left off.", "Okay, now you can go ahead",
                                  "You were in the middle of something", "Tell me the rest", "Where did we leave off?",
                                  "i\u2019m sorry what were you saying before i cut you off"])
def test_asks(text):
    assert asks_to_resume(text)


@pytest.mark.parametrize("text", ["what's the weather", "continue the list with two more colours", "I was saying hello to Dave",
                                  "go on a diet", "what did you eat", "",
                                  "go ahead and turn off the lights", "what are you", "can we go on vacation", "continue with the list",
                                  "the rest of the family is coming", "what were the scores", "what was the score", "keep going to the gym",
                                  "I cut my finger", "cut the lights off", "tell me what you think", "where are we going tomorrow?",
                                  "carry on luggage rules", "resume writing tips", "what are you talking about?"])
def test_does_not_ask(text):
    assert not asks_to_resume(text)


# ------------------------------------------------------------------ in a conversation
def make(store=None, indexer=None):
    gw = FakeGateway(reply=FIRST)
    reg = SessionRegistry(store or InMemoryConversationStore(), gw, lambda p, c: SessionConfig(user_name="Andy", assistant_name="alba"),
                          indexer=indexer)
    return reg.open("default", "pc")[0], gw


def say(s, gw, text, reply=None):
    if reply is not None:
        gw.reply = reply
    ev = list(s.submit_text(text, "Andy"))
    assert ev[-1]["type"] == "turn_committed"
    return ev[0]["turn_id"]


def cut(s, gw):
    s.interrupt(say(s, gw, "how is the roof?", FIRST), SAID)


def replies(s):
    return [e for e in s.history(0, 100) if e["kind"] == "REPLY"]


def prompt(gw):
    return text_of(gw.requests[-1]["messages"][-1])


def test_the_rest_is_kept_and_not_yet_revisited():
    s, gw = make()
    cut(s, gw)
    [r] = replies(s)
    assert r["status"] == "INTERRUPTED" and r["text"] == SAID
    assert r["meta"]["unspoken"] == REST and r["meta"]["generated"] == FIRST and r["meta"]["was_revisited"] is False


def test_kept_when_the_model_was_still_writing():
    s, gw = make()
    gw.delay = 0.02
    for ev in s.submit_text("how is the roof?", "Andy"):
        if ev["type"] == "sentence" and ev["index"] == 0:
            s.interrupt(ev["turn_id"], "I think the roof")
    [r] = replies(s)
    assert r["text"] == "I think the roof" and r["meta"]["unspoken"].startswith("needs new shingles")
    assert r["meta"]["was_revisited"] is False


def test_asked_and_said_again():
    s, gw = make()
    cut(s, gw)
    say(s, gw, "sorry, what were you saying before I cut you off?", "No problem. " + REST)
    assert f'"{REST}"' in prompt(gw) and "Nobody has heard" in prompt(gw)
    first, second = replies(s)
    assert first["meta"]["was_revisited"] is True and first["meta"]["revisited_by"] == second["entry_id"]
    assert first["meta"]["revisited_at"] > 0 and first["text"] == SAID                # the record itself doesn't change
    say(s, gw, "thanks", "You're welcome.")
    assert "Nobody has heard" not in prompt(gw)                                      # not offered again


def test_offered_but_not_said_is_not_revisited():
    s, gw = make()
    cut(s, gw)
    say(s, gw, "never mind, what time is it?", "It is noon.")
    assert "Nobody has heard" not in prompt(gw)                                      # other answers stay clean
    say(s, gw, "so, go on", "Hm, I forgot.")
    assert "Nobody has heard" in prompt(gw) and replies(s)[0]["meta"]["was_revisited"] is False
    say(s, gw, "so, go on", REST)
    assert replies(s)[0]["meta"]["was_revisited"] is True


def test_asking_long_after_still_finds_it():
    s, gw = make()
    cut(s, gw)
    for i in range(10):
        say(s, gw, f"message {i}", "Something else.")
    assert "Nobody has heard" not in prompt(gw)
    say(s, gw, "by the way, what were you saying before I cut you off?", REST)
    assert REST in prompt(gw) and replies(s)[0]["meta"]["was_revisited"] is True


def test_cut_off_again_takes_the_flag_back():
    s, gw = make()
    cut(s, gw)
    t = say(s, gw, "go on", "Sure. " + REST)
    assert replies(s)[0]["meta"]["was_revisited"] is True
    s.interrupt(t, "Sure. The north")
    first, second = replies(s)
    assert first["meta"]["was_revisited"] is False and first["meta"]["revisited_by"] == ""
    assert second["meta"]["unspoken"].startswith("side leaks")
    say(s, gw, "sorry, go on", second["meta"]["unspoken"])
    assert "side leaks near the chimney" in prompt(gw)                               # the newest one is offered
    assert replies(s)[1]["meta"]["was_revisited"] is True


def test_cut_off_late_enough_it_still_counts():
    s, gw = make()
    cut(s, gw)
    t = say(s, gw, "go on", REST + " Anyway, that is all I know about it.")
    s.interrupt(t, REST + " Anyway,")
    assert replies(s)[0]["meta"]["was_revisited"] is True


def test_a_failed_reply_revisits_nothing():
    s, gw = make()
    cut(s, gw)
    gw.mode = "error"
    list(s.submit_text("go on", "Andy"))
    assert replies(s)[0]["meta"]["was_revisited"] is False


def test_a_reply_that_failed_after_saying_it_does_not_count():
    s, gw = make()
    cut(s, gw)
    gw.reply, gw.delay = REST + " And there is more to say about it.", 0.05
    list(s.submit_text("go on", "Andy", {"turn_timeout_s": 0.75}))
    failed = s._entries[-1]
    assert failed.status.value == "FAILED" and was_said(REST, failed.text)
    assert replies(s)[0]["meta"]["was_revisited"] is False


def test_a_camera_clip_in_the_middle_of_a_turn_does_not_lose_the_offer(monkeypatch):
    s, gw = make()
    cut(s, gw)
    real = s._watch_reply

    def meanwhile(reply):
        s.submit_image(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
        real(reply)
    monkeypatch.setattr(s, "_watch_reply", meanwhile)
    say(s, gw, "go on", REST)
    assert replies(s)[0]["meta"]["was_revisited"] is True


def test_the_flag_survives_a_restart(tmp_path):
    s, gw = make(JsonlConversationStore(tmp_path))
    cut(s, gw)
    again, gw = make(JsonlConversationStore(tmp_path))
    say(again, gw, "go on", REST)
    assert "Nobody has heard" in prompt(gw)
    last, gw = make(JsonlConversationStore(tmp_path))
    assert replies(last)[0]["meta"]["was_revisited"] is True
    say(last, gw, "hi", "Hello.")
    assert "Nobody has heard" not in prompt(gw)


def test_erased_means_gone():
    s, gw = make()
    cut(s, gw)
    s.clear()
    say(s, gw, "what were you saying?", "Nothing.")
    assert "Nobody has heard" not in prompt(gw)


def test_a_tool_request_can_revisit_too():
    s, gw = make()
    cut(s, gw)
    gw.tool_result = {"called": False, "response": REST}
    s.submit_tool_request("what were you saying?", "Andy")
    assert replies(s)[0]["meta"]["was_revisited"] is True


def test_the_camera_neither_offers_nor_revisits():
    s, gw = make()
    cut(s, gw)
    gw.vision_reply = REST
    s.submit_image(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    assert "Nobody has heard" not in prompt(gw) and replies(s)[0]["meta"]["was_revisited"] is False


def test_a_store_that_fails_to_record_it_does_not_break_the_reply(monkeypatch, capsys):
    s, gw = make()
    cut(s, gw)
    real = s.store.update_status

    def broken(sid, eid, status, text, at, meta=None):
        if "revisited_by" in (meta or {}):
            raise OSError("disk full")
        return real(sid, eid, status, text, at, meta)
    monkeypatch.setattr(s.store, "update_status", broken)
    say(s, gw, "go on", REST)
    assert "was_revisited not recorded" in capsys.readouterr().out


def test_the_notice_and_long_term_memories_are_both_in_the_prompt():
    from conversation.assembler import PromptAssembler
    from conversation.model import TimelineEntry
    e = TimelineEntry(session_id="s", kind="REPLY", modality="TEXT", actor="alba", text="The roof is old. It also",
                      status="INTERRUPTED", meta={"unspoken": "leaks in spring."})
    last = PromptAssembler().assemble(SessionConfig(assistant_name="alba"), [], ["[Andy] go on"], memories=["a memory"], cut_off=e)[-1]
    text = text_of(last)
    assert "[long-term memory" in text and "a memory" in text
    assert 'without rewording it: "It also leaks in spring."' in text       # from the start of the sentence it was cut in
