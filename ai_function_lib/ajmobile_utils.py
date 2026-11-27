"""Tools the Gemma servers load for the model (ajmobile_utils.<function>).

The servers turn every public function here into a tool, using the type
hints for the parameter schema and the docstring as the description that the
FunctionGemma router reads, so each docstring says what the tool does and
when to use it. Function names are unchanged so existing tool names keep
working.

Rewritten by Beck (2026-11-27) on top of the pegasus utility services:
results are plain JSON (get_weather used to return a dataclass), local news
is limited to five headlines without article bodies (it used to download
every article on each call), and the Google key is read from the
environment as before (GOOGLE_SERVICES_SPI_KEY or GOOGLE_API_KEY).
"""

from __future__ import annotations

import os
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from pegasus.utilities.news import NewsService  # noqa: E402
from pegasus.utilities.time_calendar import TimeService  # noqa: E402
from pegasus.utilities.weather import WeatherService  # noqa: E402

_news = NewsService()
_time = TimeService()
_weather = WeatherService()


def get_the_time() -> dict:
    """Current local date and time. Use when the user asks what time or day it is."""
    now = _time.now()
    return {"current_time": now["spoken"], "timezone": now["timezone"], "iso": now["iso"]}


def get_weather(city_state: str) -> dict:
    """Current weather for a place, e.g. "Seattle, WA": condition, temperature (F), humidity, wind.

    Use when the user asks about the weather or temperature somewhere.
    """
    try:
        return _weather.current(city_state, "IMPERIAL")
    except RuntimeError:  # no Google key on this host: fall back to wttr.in
        return _weather.forecast(city_state)


def local_news() -> dict:
    """Latest New York local headlines (1010 WINS). Use when the user asks for local news."""
    return {"LOCAL_NEWS": _news.wins_local(5, False)}


def top_stories() -> dict:
    """Top headlines: local news plus world, nation, business, technology, entertainment, sports, science
    and health. Use when the user asks what is in the news."""
    out = {"LOCAL_NEWS": _news.wins_local(5, False)}
    out.update(_news.all_topics(5))
    return out
