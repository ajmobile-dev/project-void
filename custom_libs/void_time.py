#!/python/.venv/bin/python
"""
The current time for the person Void is talking to: in their time zone, from a time server when the internet is
reachable, else from this computer's clock. No extra packages.

Time zone, the first that answers:
    1. the zone passed in (the person's own, e.g. from the database)
    2. VOID_TIMEZONE in the environment, e.g. "America/New_York"
    3. this computer's zone (/etc/localtime, /etc/timezone, or TZ)
    4. UTC
Clock:
    1. SNTP (UDP 123) to time.google.com, time.cloudflare.com, time.nist.gov, pool.ntp.org: the first answer
       is also the internet check
    2. the Date header of an HTTPS request (when UDP 123 is blocked; second resolution)
    3. this computer's clock
    The offset from this computer's clock is kept for 15 minutes (1 minute when offline), so calls stay local.

    from void_time import now, now_for_llm, status
    now_for_llm()                      # 'Tuesday, December 1, 2026, 10:26 PM EST'
    now("Europe/London")               # an aware datetime
    status()                           # zone, clock source, offset, when last checked

    void_time.py [ZONE]                # prints the time and where it came from

Author: Luther (Claude, Claude Code), 2026-12-01.
"""
from __future__ import annotations

import os
import socket
import struct
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Optional
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

NTP_SERVERS = ("time.google.com", "time.cloudflare.com", "time.nist.gov", "pool.ntp.org")
HTTP_SERVERS = ("https://www.google.com", "https://www.cloudflare.com")
NTP_TIMEOUT_S = 1.5
HTTP_TIMEOUT_S = 3.0
KEEP_ONLINE_S = 15 * 60
KEEP_OFFLINE_S = 60
_NTP_EPOCH = 2_208_988_800            # seconds from 1900-01-01 to 1970-01-01


# ---------------------------------------------------------------------------------------------------------------
# Time zone
# ---------------------------------------------------------------------------------------------------------------
def _zone(name: Optional[str]) -> Optional[ZoneInfo]:
    if not name:
        return None
    try:
        return ZoneInfo(str(name).strip().lstrip(":"))
    except (ZoneInfoNotFoundError, ValueError):
        return None


def host_zone_name(localtime: Path = Path("/etc/localtime"), timezone_file: Path = Path("/etc/timezone")) -> Optional[str]:
    """This computer's IANA zone name, or None. /etc/localtime is a link into .../zoneinfo/<Area/City>."""
    try:
        target = os.path.realpath(localtime)
        if "zoneinfo/" in target:
            name = target.split("zoneinfo/", 1)[1]
            if _zone(name):
                return name
    except OSError:
        pass
    try:
        name = timezone_file.read_text().strip()
        if _zone(name):
            return name
    except OSError:
        pass
    tz = os.environ.get("TZ", "")
    return tz.lstrip(":") if _zone(tz) else None


def user_timezone(zone: Optional[str] = None) -> tuple[ZoneInfo, str]:
    """(ZoneInfo, where it came from): 'given', 'VOID_TIMEZONE', 'host' or 'default'."""
    for name, source in ((zone, "given"), (os.environ.get("VOID_TIMEZONE"), "VOID_TIMEZONE"), (host_zone_name(), "host")):
        z = _zone(name)
        if z is not None:
            return z, source
    return ZoneInfo("UTC"), "default"


# ---------------------------------------------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------------------------------------------
def sntp_offset(server: str, port: int = 123, timeout: float = NTP_TIMEOUT_S) -> float:
    """Seconds to add to this computer's clock, from one SNTP exchange (RFC 4330). Raises OSError/ValueError."""
    packet = bytearray(48)
    packet[0] = (0 << 6) | (4 << 3) | 3                  # no leap warning, version 4, client
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        t0 = time.time()
        s.sendto(bytes(packet), (server, port))
        data, _ = s.recvfrom(512)
        t3 = time.time()
    if len(data) < 48:
        raise ValueError(f"{server}: short reply")
    mode, stratum = data[0] & 7, data[1]
    if mode not in (4, 5) or stratum == 0:               # 0 = "kiss of death": the server refused
        raise ValueError(f"{server}: not a usable server reply (mode {mode}, stratum {stratum})")

    def ts(offset: int) -> float:
        sec, frac = struct.unpack("!II", data[offset:offset + 8])
        return sec - _NTP_EPOCH + frac / 2**32
    t1, t2 = ts(32), ts(40)                              # server received, server sent
    if t2 <= 0:
        raise ValueError(f"{server}: no transmit time")
    return ((t1 - t0) + (t2 - t3)) / 2


def http_date_offset(url: str, timeout: float = HTTP_TIMEOUT_S) -> float:
    """Seconds to add to this computer's clock, from a web server's Date header (whole seconds only)."""
    t0 = time.time()
    with urlopen(Request(url, method="HEAD", headers={"User-Agent": "void-time"}), timeout=timeout) as r:
        date = r.headers.get("Date")
    t3 = time.time()
    if not date:
        raise ValueError(f"{url}: no Date header")
    server = parsedate_to_datetime(date).timestamp() + 0.5   # the header drops the fraction: assume mid-second
    return server - (t0 + t3) / 2


class Clock:
    """The offset between this computer's clock and a time server, refreshed now and then."""

    def __init__(self, ntp_servers=NTP_SERVERS, http_servers=HTTP_SERVERS,
                 keep_online_s: float = KEEP_ONLINE_S, keep_offline_s: float = KEEP_OFFLINE_S):
        self.ntp_servers, self.http_servers = tuple(ntp_servers), tuple(http_servers)
        self.keep_online_s, self.keep_offline_s = keep_online_s, keep_offline_s
        self.offset, self.source, self.checked_at, self.errors = 0.0, "system", 0.0, []
        self._lock = threading.Lock()

    @property
    def online(self) -> bool:
        return self.source != "system"

    def sync(self) -> tuple[float, str]:
        """Asks the time servers now. (offset seconds, source). VOID_TIME_SERVERS=off: this computer's clock only."""
        if os.environ.get("VOID_TIME_SERVERS", "").lower() == "off":
            return self._set(0.0, "system", ["VOID_TIME_SERVERS=off"])
        errors = []
        for server in self.ntp_servers:
            try:
                return self._set(sntp_offset(server), f"ntp:{server}", errors)
            except (OSError, ValueError) as e:
                errors.append(f"ntp:{server}: {type(e).__name__}: {e}")
        for url in self.http_servers:
            try:
                return self._set(http_date_offset(url), f"http-date:{url}", errors)
            except (OSError, ValueError) as e:
                errors.append(f"http-date:{url}: {type(e).__name__}: {e}")
        return self._set(0.0, "system", errors)

    def _set(self, offset: float, source: str, errors: list) -> tuple[float, str]:
        self.offset, self.source, self.checked_at, self.errors = offset, source, time.time(), errors
        return offset, source

    def stale(self) -> bool:
        keep = self.keep_online_s if self.online else self.keep_offline_s
        return not self.checked_at or time.time() - self.checked_at > keep

    def get(self, force: bool = False, wait: bool = True) -> tuple[float, str]:
        """The kept offset, asking again when it is older than it may be. wait=False never blocks: a stale offset is
        returned at once and refreshed in the background (for spoken turns, which must not wait on the network)."""
        if not wait:
            if (force or self.stale()) and self._lock.acquire(blocking=False):
                def refresh():
                    try:
                        self.sync()
                    finally:
                        self._lock.release()
                threading.Thread(target=refresh, daemon=True, name="void-time-sync").start()
            return self.offset, self.source
        with self._lock:
            if force or self.stale():
                return self.sync()
            return self.offset, self.source

    def timestamp(self, force: bool = False, wait: bool = True) -> float:
        offset, _ = self.get(force, wait)
        return time.time() + offset


_clock = Clock()


# ---------------------------------------------------------------------------------------------------------------
# What callers use
# ---------------------------------------------------------------------------------------------------------------
def timestamp(wait: bool = False) -> float:
    """Seconds since 1970 by the time server (when reached). Never waits on the network unless wait=True."""
    return _clock.timestamp(wait=wait)


def now(zone: Optional[str] = None, clock: Optional[Clock] = None, wait: bool = True) -> datetime:
    """The current time in the person's zone, as an aware datetime."""
    tz, _ = user_timezone(zone)
    return datetime.fromtimestamp((clock or _clock).timestamp(wait=wait), tz=tz)


def format_for_llm(moment: datetime) -> str:
    """'Tuesday, December 1, 2026, 10:26 PM EST': weekday, date, 12-hour time and the zone's short name."""
    hour = moment.strftime("%I").lstrip("0") or "12"
    return f"{moment.strftime('%A, %B')} {moment.day}, {moment.year}, {hour}:{moment.strftime('%M %p')} {moment.tzname()}"


def stamp(ts: float, zone: Optional[str] = None) -> str:
    """format_for_llm for a given moment (seconds since 1970), in the person's zone."""
    return format_for_llm(datetime.fromtimestamp(ts, tz=user_timezone(zone)[0]))


def clock_time(ts: float, zone: Optional[str] = None) -> str:
    """'22:26:05' in the person's zone: short per-message times."""
    return datetime.fromtimestamp(ts, tz=user_timezone(zone)[0]).strftime("%H:%M:%S")


def now_for_llm(zone: Optional[str] = None, clock: Optional[Clock] = None, wait: bool = True) -> str:
    return format_for_llm(now(zone, clock, wait))


def status(zone: Optional[str] = None, clock: Optional[Clock] = None) -> dict:
    c = clock or _clock
    tz, tz_source = user_timezone(zone)
    offset, source = c.get()
    moment = datetime.fromtimestamp(time.time() + offset, tz=tz)
    return {"time": format_for_llm(moment), "iso": moment.isoformat(timespec="seconds"),
            "zone": str(tz.key), "zone_source": tz_source, "clock": source, "online": c.online,
            "offset_s": round(offset, 3), "checked_utc": datetime.fromtimestamp(c.checked_at, timezone.utc).isoformat(timespec="seconds"),
            "errors": c.errors}


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(status(sys.argv[1] if len(sys.argv) > 1 else None), indent=1))
