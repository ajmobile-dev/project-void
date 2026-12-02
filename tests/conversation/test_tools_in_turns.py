"""Tools inside spoken turns (SessionConfig.tools_in_turns): route once, record the tool, then the normal reply."""
from conftest import FakeGateway, text_of

from conversation.model import EntryKind, EntryStatus, SessionConfig
from conversation.registry import SessionRegistry
from conversation.store import InMemoryConversationStore

WEATHER = {"called": True, "status": "success", "function_name": "ajmobile_utils.get_weather",
           "arguments": {"city_state": "Brooklyn, NY"}, "result": {"temperature": 46, "condition": "Cloudy"}}


def make(tools="auto", reply="It is cloudy and 46 degrees.", **cfg):
    gw = FakeGateway(reply=reply)
    config = SessionConfig(user_name="Andy", assistant_name="Void", tools_in_turns=tools, turn_timeout_s=5,
                           speech_wait_s=2, **cfg)
    s, _ = SessionRegistry(InMemoryConversationStore(), gw, lambda p, c: config).open("default", "pc")
    return s, gw


def kinds(s):
    return [e.kind for e in s._entries]


def test_off_by_default_routes_nothing():
    s, gw = make(tools="off")
    list(s.submit_text("weather in Brooklyn?", "Andy"))
    assert not [r for r in gw.requests if r["kind"] == "route"]
    assert EntryKind.TOOL_CALL not in kinds(s)


def test_a_tool_runs_before_the_reply_and_the_reply_sees_its_result():
    s, gw = make()
    gw.route_result = WEATHER
    ev = list(s.submit_text("What's the weather in Brooklyn?", "Andy"))
    assert ev[0]["type"] == "turn_started" and ev[-1]["type"] == "turn_committed"
    assert [e["text"] for e in ev if e["type"] == "sentence"] == ["It is cloudy and 46 degrees."]
    call, result = [e for e in s._entries if e.kind in (EntryKind.TOOL_CALL, EntryKind.TOOL_RESULT)]
    assert call.meta["function"] == "ajmobile_utils.get_weather" and call.meta["arguments"] == {"city_state": "Brooklyn, NY"}
    assert '"temperature": 46' in result.text and call.turn_id == result.turn_id == ev[0]["turn_id"]
    prompt = " ".join(text_of(m) for m in gw.last("stream")["messages"])
    assert "Cloudy" in prompt                          # the spoken reply was generated with the tool result in view
    reply = [e for e in s._entries if e.kind is EntryKind.REPLY][-1]
    assert reply.status is EntryStatus.COMMITTED and reply.context_upto_seq >= result.seq
    assert reply.meta["tool_step"]["called"] and reply.meta["tool_step"]["function"] == "ajmobile_utils.get_weather"


def test_no_tool_needed_records_nothing_and_replies_normally():
    s, gw = make(reply="Doing great, thanks.")
    ev = list(s.submit_text("how are you?", "Andy"))
    assert len([r for r in gw.requests if r["kind"] == "route"]) == 1
    assert EntryKind.TOOL_CALL not in kinds(s) and ev[-1]["type"] == "turn_committed"
    assert [e for e in s._entries if e.kind is EntryKind.REPLY][-1].meta["tool_step"]["called"] is False


def test_a_failing_router_never_breaks_the_spoken_reply():
    s, gw = make(reply="I'm here.")
    gw.route_result = RuntimeError("router down")
    ev = list(s.submit_text("weather?", "Andy"))
    assert ev[-1]["type"] == "turn_committed" and [e["text"] for e in ev if e["type"] == "sentence"] == ["I'm here."]
    reply = [e for e in s._entries if e.kind is EntryKind.REPLY][-1]
    assert "router down" in reply.meta["tool_step"]["error"]


def test_per_call_option_overrides_the_session_setting():
    s, gw = make(tools="off")
    gw.route_result = WEATHER
    list(s.submit_text("weather?", "Andy", {"tools": "auto"}))
    assert EntryKind.TOOL_RESULT in kinds(s)
    s2, gw2 = make(tools="auto")
    gw2.route_result = WEATHER
    list(s2.submit_text("weather?", "Andy", {"tools": "off"}))
    assert EntryKind.TOOL_RESULT not in kinds(s2)


def test_long_results_are_kept_short_on_the_timeline():
    s, gw = make(tool_result_chars=50)
    gw.route_result = {**WEATHER, "result": "x" * 500}
    list(s.submit_text("weather?", "Andy"))
    result = [e for e in s._entries if e.kind is EntryKind.TOOL_RESULT][0]
    assert len(result.text) == 50 and result.meta["truncated"] is True


def test_a_gateway_without_route_tool_just_replies():
    s, gw = make()

    class NoRouter(FakeGateway):
        route_tool = None
    s.gateway = NoRouter(reply="Hi.")
    ev = list(s.submit_text("weather?", "Andy"))
    assert ev[-1]["type"] == "turn_committed" and EntryKind.TOOL_CALL not in kinds(s)


def test_the_existing_tool_request_still_records_the_same_entries():
    s, gw = make(tools="off")
    out = s.submit_tool_request("time?", "Andy")
    assert out["response"] == "It is noon."
    assert [e["kind"] for e in out["entries"]] == ["UTTERANCE", "TOOL_CALL", "TOOL_RESULT", "REPLY"]
