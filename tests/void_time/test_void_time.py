"""void_time: zone order, SNTP against a local fake server, offline fallback, cache, and the text the model sees."""
import os
import socket
import struct
import sys
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, "/python/custom_libs")
import void_time  # noqa: E402
from void_time import Clock, format_for_llm, host_zone_name, now, sntp_offset, user_timezone  # noqa: E402

NTP_EPOCH = 2_208_988_800


def fake_ntp(offset_s: float, stratum: int = 2):
    """A one-thread SNTP server on 127.0.0.1 that is `offset_s` ahead of this computer. Returns (port, stop)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(0.2)
    stop = threading.Event()

    def stamp(t):
        t += NTP_EPOCH
        return struct.pack("!II", int(t), int((t % 1) * 2**32))

    def serve():
        while not stop.is_set():
            try:
                _, addr = s.recvfrom(64)
            except socket.timeout:
                continue
            now_ = time.time() + offset_s
            reply = bytearray(48)
            reply[0], reply[1] = (0 << 6) | (4 << 3) | 4, stratum
            reply[32:40], reply[40:48] = stamp(now_), stamp(now_)
            s.sendto(bytes(reply), addr)
        s.close()
    threading.Thread(target=serve, daemon=True).start()
    return s.getsockname()[1], stop


def closed_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(autouse=True)
def time_servers_on(monkeypatch):
    """tests/conftest.py switches real time servers off; these tests use local fakes, so the switch is lifted."""
    monkeypatch.delenv("VOID_TIME_SERVERS", raising=False)


def test_sntp_reads_a_servers_offset():
    port, stop = fake_ntp(3600.0)
    try:
        assert abs(sntp_offset("127.0.0.1", port) - 3600.0) < 0.05
    finally:
        stop.set()


def test_a_refusing_server_is_not_trusted():
    port, stop = fake_ntp(0.0, stratum=0)
    try:
        with pytest.raises(ValueError):
            sntp_offset("127.0.0.1", port)
    finally:
        stop.set()


def test_clock_uses_the_first_server_that_answers(monkeypatch):
    port, stop = fake_ntp(-120.0)
    monkeypatch.setattr(void_time, "sntp_offset", lambda server, *a, **k: sntp_offset("127.0.0.1", port, 0.5)
                        if server == "good" else (_ for _ in ()).throw(OSError("unreachable")))
    try:
        c = Clock(ntp_servers=("bad", "good"), http_servers=())
        offset, source = c.sync()
        assert source == "ntp:good" and abs(offset + 120.0) < 0.05 and c.online
        assert any("ntp:bad" in e for e in c.errors)
    finally:
        stop.set()


def test_offline_falls_back_to_this_computers_clock():
    c = Clock(ntp_servers=("127.0.0.1",), http_servers=(f"http://127.0.0.1:{closed_port()}",))
    offset, source = c.sync()                            # nothing listens on 127.0.0.1:123: refused at once
    assert (offset, source) == (0.0, "system") and not c.online and len(c.errors) == 2


def test_the_offset_is_kept_and_not_asked_for_every_call(monkeypatch):
    calls = []
    monkeypatch.setattr(void_time, "sntp_offset", lambda *a, **k: calls.append(1) or 5.0)
    c = Clock(ntp_servers=("x",), http_servers=(), keep_online_s=60)
    c.get(); c.get(); c.get()
    assert len(calls) == 1
    c.checked_at -= 61
    c.get()
    assert len(calls) == 2
    c.get(force=True)
    assert len(calls) == 3


def test_offline_is_asked_again_sooner(monkeypatch):
    monkeypatch.setattr(void_time, "sntp_offset", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    c = Clock(ntp_servers=("x",), http_servers=(), keep_offline_s=1)
    c.get()
    c.checked_at -= 2
    c.get()
    assert c.source == "system"


def test_zone_order(monkeypatch, tmp_path):
    monkeypatch.setenv("VOID_TIMEZONE", "Europe/London")
    assert user_timezone("America/Chicago") == (ZoneInfo("America/Chicago"), "given")
    assert user_timezone() == (ZoneInfo("Europe/London"), "VOID_TIMEZONE")
    assert user_timezone("Not/AZone")[1] == "VOID_TIMEZONE"           # a bad name is skipped, not fatal
    monkeypatch.delenv("VOID_TIMEZONE")
    monkeypatch.setattr(void_time, "host_zone_name", lambda: None)
    assert user_timezone() == (ZoneInfo("UTC"), "default")


def test_host_zone_from_the_localtime_link(tmp_path):
    link = tmp_path / "localtime"
    os.symlink("/usr/share/zoneinfo/America/New_York", link)
    assert host_zone_name(link, tmp_path / "none") == "America/New_York"
    tzfile = tmp_path / "timezone"
    tzfile.write_text("Asia/Tokyo\n")
    assert host_zone_name(tmp_path / "missing", tzfile) == "Asia/Tokyo"


def test_the_text_the_model_sees_has_weekday_date_time_and_zone():
    t = datetime(2026, 12, 1, 22, 26, tzinfo=ZoneInfo("America/New_York"))
    assert format_for_llm(t) == "Tuesday, December 1, 2026, 10:26 PM EST"
    assert format_for_llm(datetime(2026, 7, 4, 0, 5, tzinfo=ZoneInfo("America/New_York"))) == "Saturday, July 4, 2026, 12:05 AM EDT"


def test_now_is_in_the_given_zone_with_the_servers_offset(monkeypatch):
    monkeypatch.setattr(void_time, "sntp_offset", lambda *a, **k: 7200.0)
    c = Clock(ntp_servers=("x",), http_servers=())
    t = now("Asia/Tokyo", c)
    assert t.tzinfo == ZoneInfo("Asia/Tokyo") and abs(t.timestamp() - (time.time() + 7200)) < 1


def test_time_servers_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("VOID_TIME_SERVERS", "off")
    monkeypatch.setattr(void_time, "sntp_offset", lambda *a, **k: (_ for _ in ()).throw(AssertionError("asked")))
    assert Clock(ntp_servers=("x",)).sync() == (0.0, "system")
