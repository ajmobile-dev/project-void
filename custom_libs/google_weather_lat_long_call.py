#!/usr/bin/env python

import os
api_key = os.environ.get("GOOGLE_SERVICES_SPI_KEY")

import os
from dataclasses import dataclass
from typing import Any, Literal
import requests

type UnitsSystem = Literal["IMPERIAL", "METRIC"]


@dataclass(frozen=True, slots=True)
class CoordinateWeatherReport:
    latitude: float
    longitude: float
    timezone_id: str
    is_daytime: bool
    condition: str
    temperature: float
    feels_like: float
    dew_point: float
    temp_unit: str
    relative_humidity: int
    wind_speed: float
    wind_gust: float
    wind_unit: str
    wind_direction: str
    uv_index: int
    cloud_cover: int
    precipitation_prob: int
    thunderstorm_prob: int


def validate_coordinates(lat: float, lon: float) -> None:
    """Ensures latitude and longitude fall within valid geographic bounds."""
    if not (-90.0 <= lat <= 90.0):
        raise ValueError(f"Latitude must be between -90 and 90. Got: {lat}")
    if not (-180.0 <= lon <= 180.0):
        raise ValueError(f"Longitude must be between -180 and 180. Got: {lon}")


def get_weather_by_coords(
    latitude: float,
    longitude: float,
    api_key: str,
    units: UnitsSystem = "IMPERIAL",
) -> CoordinateWeatherReport:
    """
    Queries the Google Weather API v1 directly using latitude and longitude.
    """
    validate_coordinates(latitude, longitude)

    url = "https://weather.googleapis.com/v1/currentConditions:lookup"
    params: dict[str, Any] = {
        "key": api_key,
        "location.latitude": latitude,
        "location.longitude": longitude,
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
    dew_obj = data.get("dewPoint", {})
    wind_obj = data.get("wind", {})
    precip_prob = (
        data.get("precipitation", {})
        .get("probability", {})
        .get("percent", 0)
    )

    temp_unit_label = "°F" if temp_obj.get("unit") == "FAHRENHEIT" else "°C"
    wind_speed_val = wind_obj.get("speed", {}).get("value", 0.0)
    wind_gust_val = wind_obj.get("gust", {}).get("value", 0.0)
    wind_unit_raw = wind_obj.get("speed", {}).get("unit", "")
    wind_unit_label = "mph" if "MILES" in wind_unit_raw else "km/h"

    return CoordinateWeatherReport(
        latitude=latitude,
        longitude=longitude,
        timezone_id=data.get("timeZone", {}).get("id", "UTC"),
        is_daytime=bool(data.get("isDaytime", True)),
        condition=condition_desc,
        temperature=float(temp_obj.get("degrees", 0.0)),
        feels_like=float(feels_obj.get("degrees", 0.0)),
        dew_point=float(dew_obj.get("degrees", 0.0)),
        temp_unit=temp_unit_label,
        relative_humidity=int(data.get("relativeHumidity", 0)),
        wind_speed=float(wind_speed_val),
        wind_gust=float(wind_gust_val),
        wind_unit=wind_unit_label,
        wind_direction=wind_obj.get("direction", {}).get("cardinal", "N/A"),
        uv_index=int(data.get("uvIndex", 0)),
        cloud_cover=int(data.get("cloudCover", 0)),
        precipitation_prob=int(precip_prob),
        thunderstorm_prob=int(data.get("thunderstormProbability", 0)),
    )


if __name__ == "__main__":
    if not api_key:
        raise SystemExit("Error: Set the GOOGLE_MAPS_API_KEY environment variable.")

    # Example coordinates: Manhattan, New York, NY
    target_lat = 40.7580
    target_lon = -73.9855

    try:
        report = get_weather_by_coords(target_lat, target_lon, api_key, units="IMPERIAL")
        day_status = "Daytime" if report.is_daytime else "Nighttime"

        print(f"Coordinates:        ({report.latitude:.4f}, {report.longitude:.4f})")
        print(f"Time Zone:          {report.timezone_id} ({day_status})")
        print(f"Condition:          {report.condition}")
        print(f"Temperature:        {report.temperature:.1f}{report.temp_unit} (Feels like {report.feels_like:.1f}{report.temp_unit})")
        print(f"Dew Point:          {report.dew_point:.1f}{report.temp_unit}")
        print(f"Humidity:           {report.relative_humidity}%")
        print(f"Wind:               {report.wind_speed:.1f} {report.wind_unit} {report.wind_direction} (Gusts: {report.wind_gust:.1f} {report.wind_unit})")
        print(f"Precipitation Prob: {report.precipitation_prob}% (Thunderstorm: {report.thunderstorm_prob}%)")
        print(f"Cloud Cover:        {report.cloud_cover}%")
        print(f"UV Index:           {report.uv_index}")
    except requests.HTTPError as err:
        print(f"HTTP Error {err.response.status_code}: {err.response.text}")
    except Exception as exc:
        print(f"Error: {exc}")