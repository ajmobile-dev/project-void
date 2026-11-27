"""WeatherService: current conditions and forecast.

Pegasus service 2 (Weather). Consolidates custom_libs/google_weather_call.py,
custom_libs/google_weather_lat_long_call.py and the wttr.in helpers in
timing_utils.py.

Fixed: ajmobile_utils.get_weather returned a dataclass, which is not JSON and
breaks the tool reply; results here are plain dicts.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

from typing import Any

from pegasus.common import BeckService, expose, service_method

from .google_keys import google_key

GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
CURRENT_URL = "https://weather.googleapis.com/v1/currentConditions:lookup"


def parse_google_current(data: dict, address: str, lat: float, lng: float) -> dict:
    temp = data.get("temperature", {})
    feels = data.get("feelsLikeTemperature", {})
    wind = data.get("wind", {})
    wind_unit = wind.get("speed", {}).get("unit", "")
    return {
        "source": "google",
        "location": address,
        "latitude": lat,
        "longitude": lng,
        "condition": data.get("weatherCondition", {}).get("description", {}).get("text", "Unknown"),
        "temperature": float(temp.get("degrees", 0.0)),
        "feels_like": float(feels.get("degrees", 0.0)),
        "temp_unit": "F" if temp.get("unit") == "FAHRENHEIT" else "C",
        "humidity_pct": int(data.get("relativeHumidity", 0)),
        "wind_speed": float(wind.get("speed", {}).get("value", 0.0)),
        "wind_unit": "mph" if "MILES" in wind_unit else "km/h",
        "wind_direction": wind.get("direction", {}).get("cardinal", "N/A"),
        "uv_index": int(data.get("uvIndex", 0)),
        "cloud_cover_pct": int(data.get("cloudCover", 0)),
        "precipitation_pct": int(data.get("precipitation", {}).get("probability", {}).get("percent", 0)),
    }


def parse_wttr(data: dict) -> dict:
    area = (data.get("nearest_area") or [{}])[0]
    cur = (data.get("current_condition") or [{}])[0]
    days = []
    for day in data.get("weather", []):
        astro = (day.get("astronomy") or [{}])[0]
        hourly = day.get("hourly", [])
        noon = hourly[4].get("weatherDesc", [{}])[0].get("value") if len(hourly) >= 5 else None
        days.append({"date": day.get("date"), "max_f": day.get("maxtempF"), "min_f": day.get("mintempF"),
                     "max_c": day.get("maxtempC"), "min_c": day.get("mintempC"), "uv_index": day.get("uvIndex"),
                     "midday": noon, "sunrise": astro.get("sunrise"), "sunset": astro.get("sunset")})
    return {
        "source": "wttr.in",
        "location": ", ".join(x for x in (area.get("areaName", [{}])[0].get("value"),
                                           area.get("region", [{}])[0].get("value")) if x),
        "condition": (cur.get("weatherDesc") or [{}])[0].get("value"),
        "temp_f": cur.get("temp_F"), "temp_c": cur.get("temp_C"),
        "feels_like_f": cur.get("FeelsLikeF"), "feels_like_c": cur.get("FeelsLikeC"),
        "humidity_pct": cur.get("humidity"), "wind_kmph": cur.get("windspeedKmph"),
        "wind_direction": cur.get("winddir16Point"), "forecast": days,
    }


@expose
class WeatherService(BeckService):
    object_id = "pegasus.weather"

    def _get(self, url: str, params: dict[str, Any], timeout: float = 10.0) -> dict:
        import requests

        resp = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": "pegasus-weather"})
        resp.raise_for_status()
        return resp.json()

    @service_method
    def geocode(self, place: str) -> dict:
        """Place name -> latitude, longitude and formatted address (Google Geocoding)."""
        data = self._get(GEOCODE_URL, {"address": place, "key": google_key()})
        if data.get("status") != "OK" or not data.get("results"):
            raise ValueError(f"[not_found] could not geocode {place!r}: {data.get('status')}")
        top = data["results"][0]
        loc = top["geometry"]["location"]
        return {"latitude": float(loc["lat"]), "longitude": float(loc["lng"]), "address": top["formatted_address"]}

    @service_method
    def current(self, place: str, units: str = "IMPERIAL") -> dict:
        """Current conditions for a place (Google Weather API)."""
        geo = self.geocode(place)
        return self.current_at(geo["latitude"], geo["longitude"], units, geo["address"])

    @service_method
    def current_at(self, latitude: float, longitude: float, units: str = "IMPERIAL", label: str = "") -> dict:
        """Current conditions at coordinates (google_weather_lat_long_call)."""
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("[bad_argument] coordinates out of range")
        if units not in ("IMPERIAL", "METRIC"):
            raise ValueError("[bad_argument] units must be IMPERIAL or METRIC")
        data = self._get(CURRENT_URL, {"key": google_key(), "location.latitude": latitude,
                                       "location.longitude": longitude, "unitsSystem": units})
        return parse_google_current(data, label or f"{latitude:.4f},{longitude:.4f}", latitude, longitude)

    @service_method
    def forecast(self, place: str = "") -> dict:
        """Current conditions plus a 3-day forecast from wttr.in (no key needed)."""
        import urllib.parse

        return parse_wttr(self._get(f"https://wttr.in/{urllib.parse.quote(place)}", {"format": "j1"}, 15))
