"""TimeService: current time, date and timezone in forms an LLM reads well.

Pegasus service 1 (Time and calendar). Replaces get_the_time in
ai_function_lib/ajmobile_utils.py; mirrors the formats in
custom_libs/timing_utils.py, which stays in place because the Void runtime
imports it.

Fixed: timing_utils.current_zone() returned the month name ("%B").

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pegasus.common import BeckService, expose, service_method


def _zone(tz: str | None):
    if not tz:
        return datetime.now().astimezone().tzinfo
    try:
        return ZoneInfo(tz)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"[bad_timezone] {tz}") from exc


def now_info(tz: str | None = None, now: datetime | None = None) -> dict:
    """Pure function behind TimeService.now (testable with a fixed datetime)."""
    current = (now or datetime.now(timezone.utc)).astimezone(_zone(tz))
    return {
        "iso": current.isoformat(timespec="seconds"),
        "utc": current.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "date": current.strftime("%A, %B %d, %Y").replace(" 0", " "),
        "time": current.strftime("%I:%M %p").lstrip("0"),
        "timezone": current.strftime("%Z") or str(current.tzinfo),
        "utc_offset": current.strftime("%z"),
        "weekday": current.strftime("%A"),
        "spoken": current.strftime("%I:%M %p on %A, %B %d, %Y").lstrip("0").replace(" 0", " "),
        "unix": int(current.timestamp()),
    }


@expose
class TimeService(BeckService):
    object_id = "pegasus.time"

    @service_method
    def now(self, tz: str | None = None) -> dict:
        """Current date and time (local zone of the host, or an IANA zone like 'America/New_York')."""
        return now_info(tz)

    @service_method
    def convert(self, iso_datetime: str, to_tz: str) -> dict:
        """Convert an ISO-8601 timestamp to another time zone."""
        dt = datetime.fromisoformat(iso_datetime)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return now_info(to_tz, dt)

    @service_method
    def llm_timestamp(self) -> str:
        """'[Timestamp: 2026-11-27 14:02:11 UTC]', the prefix the servers put on prompts."""
        return datetime.now(timezone.utc).strftime("[Timestamp: %Y-%m-%d %H:%M:%S UTC]")
