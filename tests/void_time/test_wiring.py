"""void_time wired in: the broker's [now] line and message times, the time tool's text, and no network wait in turns."""
import re

import pytest
import sys
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, "/python/custom_libs")
import void_time  # noqa: E402
from conversation.assembler import PromptAssembler  # noqa: E402
from conversation.model import EntryKind, Modality, SessionConfig, TimelineEntry  # noqa: E402

TUE_2226_EST = datetime(2026, 12, 1, 22, 26, 5, tzinfo=ZoneInfo("America/New_York")).timestamp()


def prompt_text(config, ts=TUE_2226_EST):
    entry = TimelineEntry(session_id="s", kind=EntryKind.UTTERANCE, modality=Modality.TEXT, actor="Andy", text="hi",
                          observed_at=ts - 60)
    msgs = PromptAssembler().assemble(config, [entry], [], now=ts)
    return "\n".join(m["content"] if isinstance(m["content"], str) else "" for m in msgs)


@pytest.fixture(autouse=True)
def time_servers_on(monkeypatch):
    """tests/conftest.py switches real time servers off; these tests use local fakes, so the switch is lifted."""
    monkeypatch.delenv("VOID_TIME_SERVERS", raising=False)


def test_now_line_is_in_the_sessions_zone_with_weekday():
    text = prompt_text(SessionConfig(timezone="America/New_York"))
    assert "[now Tuesday, December 1, 2026, 10:26 PM EST]" in text
    assert "22:25:05" in text                                  # the message time, same zone


def test_a_cloud_hosts_utc_does_not_leak_in(monkeypatch):
    monkeypatch.setenv("VOID_TIMEZONE", "America/New_York")
    monkeypatch.setattr(void_time, "host_zone_name", lambda: "UTC")
    assert "10:26 PM EST" in prompt_text(SessionConfig())      # blank session zone -> VOID_TIMEZONE, not the host
    assert "Wednesday, December 2, 2026, 12:26 PM JST" in prompt_text(SessionConfig(timezone="Asia/Tokyo"))


def test_the_zone_does_not_stick_after_one_prompt(monkeypatch):
    monkeypatch.setenv("VOID_TIMEZONE", "UTC")
    prompt_text(SessionConfig(timezone="Asia/Tokyo"))
    assert "UTC" in void_time.stamp(TUE_2226_EST, None) and "JST" not in prompt_text(SessionConfig())


def test_the_time_tool_and_persona_time_are_local_and_readable(monkeypatch):
    import timing_utils
    monkeypatch.setenv("VOID_TIMEZONE", "America/New_York")
    text = timing_utils.get_llm_readable_timestamp_cleaned()
    assert re.fullmatch(r"\w+day, \w+ \d{1,2}, \d{4}, \d{1,2}:\d\d [AP]M E[SD]T", text), text


def test_wait_false_never_blocks_on_a_slow_time_server(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(void_time, "sntp_offset", lambda *a, **k: release.wait(5) and 3.0)
    c = void_time.Clock(ntp_servers=("slow",), http_servers=())
    t = time.monotonic()
    offset, source = c.get(wait=False)
    assert time.monotonic() - t < 0.2 and (offset, source) == (0.0, "system")     # answered at once
    release.set()
    for _ in range(50):
        if c.source != "system":
            break
        time.sleep(0.02)
    assert c.get(wait=False) == (3.0, "ntp:slow")                                  # refreshed in the background
