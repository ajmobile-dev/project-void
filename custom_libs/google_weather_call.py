#!/usr/bin/env python

import os
from dataclasses import dataclass
from typing import Any, Literal
import requests

type UnitsSystem = Literal["IMPERIAL", "METRIC"]


@dataclass(frozen=True, slots=True)
class WeatherReport:
    resolved_address: str
    latitude: float
    longitude: float
    condition: str
    temperature: float
    feels_like: float
    temp_unit: str
    relative_humidity: int
    wind_speed: float
    wind_unit: str
    wind_direction: str
    uv_index: int
    cloud_cover: int
    precipitation_prob: int


def geocode_city(city_name: str, api_key: str) -> tuple[float, float, str]:
    """Resolves a city name to (latitude, longitude, formatted_address) via Google Geocoding API."""
    url = "https://maps.googleapis.com/maps/api/geocode/json"
    params = {"address": city_name, "key": api_key}

    response = requests.get(url, params=params, timeout=10)
    response.raise_for_status()
    data = response.json()

    if data.get("status") != "OK" or not data.get("results"):
        raise ValueError(f"Could not geocode city '{city_name}': {data.get('status')}")

    top_hit = data["results"][0]
    loc = top_hit["geometry"]["location"]
    return float(loc["lat"]), float(loc["lng"]), top_hit["formatted_address"]


def get_city_weather(
    city_name: str,
    api_key: str,
    units: UnitsSystem = "IMPERIAL",
) -> WeatherReport:
    """
    Fetches live weather conditions for a given city using the Google Weather API v1.
    """
    lat, lng, formatted_address = geocode_city(city_name, api_key)

    url = "https://weather.googleapis.com/v1/currentConditions:lookup"
    params: dict[str, Any] = {
        "key": api_key,
        "location.latitude": lat,
        "location.longitude": lng,
        "unitsSystem": units,
    }

    response = requests.get(url, params=params, timeout=10)
    response.raise_for_status()
    data = response.json()

    condition_desc = (
        data.get("weatherCondition", {})
        .get("description", {})
        .get("text", "Unknown")
    )
    temp_obj = data.get("temperature", {})
    feels_obj = data.get("feelsLikeTemperature", {})
    wind_obj = data.get("wind", {})
    precip_prob = (
        data.get("precipitation", {})
        .get("probability", {})
        .get("percent", 0)
    )

    temp_unit_label = "°F" if temp_obj.get("unit") == "FAHRENHEIT" else "°C"
    wind_speed_val = wind_obj.get("speed", {}).get("value", 0.0)
    wind_unit_raw = wind_obj.get("speed", {}).get("unit", "")
    wind_unit_label = "mph" if "MILES" in wind_unit_raw else "km/h"

    return WeatherReport(
        resolved_address=formatted_address,
        latitude=lat,
        longitude=lng,
        condition=condition_desc,
        temperature=float(temp_obj.get("degrees", 0.0)),
        feels_like=float(feels_obj.get("degrees", 0.0)),
        temp_unit=temp_unit_label,
        relative_humidity=int(data.get("relativeHumidity", 0)),
        wind_speed=float(wind_speed_val),
        wind_unit=wind_unit_label,
        wind_direction=wind_obj.get("direction", {}).get("cardinal", "N/A"),
        uv_index=int(data.get("uvIndex", 0)),
        cloud_cover=int(data.get("cloudCover", 0)),
        precipitation_prob=int(precip_prob),
    )


if __name__ == "__main__":
    api_key = os.environ.get("GOOGLE_SERVICES_SPI_KEY")
    if not api_key:
        raise SystemExit("Error: Set the GOOGLE_MAPS_API_KEY environment variable.")

    target_city = "Seattle, WA"

    try:
        report = get_city_weather(target_city, api_key, units="IMPERIAL")
        print(f"Weather for {report.resolved_address} ({report.latitude:.4f}, {report.longitude:.4f})")
        print(f"Condition:          {report.condition}")
        print(f"Temperature:        {report.temperature:.1f}{report.temp_unit} (Feels like {report.feels_like:.1f}{report.temp_unit})")
        print(f"Humidity:           {report.relative_humidity}%")
        print(f"Wind:               {report.wind_speed:.1f} {report.wind_unit} {report.wind_direction}")
        print(f"Precipitation Prob: {report.precipitation_prob}%")
        print(f"Cloud Cover:        {report.cloud_cover}%")
        print(f"UV Index:           {report.uv_index}")
    except requests.HTTPError as err:
        print(f"HTTP Error {err.response.status_code}: {err.response.text}")
    except Exception as exc:
        print(f"Error: {exc}")