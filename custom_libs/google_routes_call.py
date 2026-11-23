#!/usr/bin/env python
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
import requests

type RoutingPreference = Literal["TRAFFIC_AWARE", "TRAFFIC_AWARE_OPTIMAL"]
type SpeedCategory = Literal["NORMAL", "SLOW", "TRAFFIC_JAM"]


@dataclass(frozen=True, slots=True)
class TrafficRouteResult:
    origin: str
    destination: str
    distance_meters: int
    duration_with_traffic: timedelta
    static_duration: timedelta
    traffic_delay: timedelta
    speed_intervals: list[dict[str, Any]]

    @property
    def distance_miles(self) -> float:
        return self.distance_meters * 0.000621371


def parse_google_duration(duration_str: str) -> timedelta:
    """Converts Google's duration string (e.g., '1425s') into a timedelta."""
    seconds = float(duration_str.rstrip("s"))
    return timedelta(seconds=seconds)


def get_route_traffic(
    origin_address: str,
    destination_address: str,
    api_key: str,
    routing_preference: RoutingPreference = "TRAFFIC_AWARE_OPTIMAL",
    departure_time: datetime | None = None,
) -> TrafficRouteResult:
    """
    Queries the Google Routes API v2 for travel time and live traffic data.
    """
    url = "https://routes.googleapis.com/directions/v2:computeRoutes"

    # FieldMask is required by Routes API v2 and controls billing/payload size
    field_mask = ",".join([
        "routes.distanceMeters",
        "routes.duration",
        "routes.staticDuration",
        "routes.travelAdvisory.speedReadingIntervals",
        "routes.polyline.encodedPolyline",  # Required when requesting TRAFFIC_ON_POLYLINE
    ])

    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": field_mask,
    }

    payload: dict[str, Any] = {
        "origin": {"address": origin_address},
        "destination": {"address": destination_address},
        "travelMode": "DRIVE",
        "routingPreference": routing_preference,
        "extraComputations": ["TRAFFIC_ON_POLYLINE"],
    }

    # If provided, departureTime must be in the future formatted as RFC 3339 UTC
    if departure_time is not None:
        utc_time = departure_time.astimezone(timezone.utc)
        payload["departureTime"] = utc_time.strftime("%Y-%m-%dT%H:%M:%SZ")

    response = requests.post(url, headers=headers, json=payload, timeout=10)
    response.raise_for_status()
    data = response.json()

    routes = data.get("routes", [])
    if not routes:
        raise ValueError(f"No route found between '{origin_address}' and '{destination_address}'.")

    route = routes[0]
    duration_with_traffic = parse_google_duration(route["duration"])
    static_duration = parse_google_duration(route["staticDuration"])
    traffic_delay = max(timedelta(0), duration_with_traffic - static_duration)

    intervals = route.get("travelAdvisory", {}).get("speedReadingIntervals", [])

    return TrafficRouteResult(
        origin=origin_address,
        destination=destination_address,
        distance_meters=route["distanceMeters"],
        duration_with_traffic=duration_with_traffic,
        static_duration=static_duration,
        traffic_delay=traffic_delay,
        speed_intervals=intervals,
    )


if __name__ == "__main__":
    api_key = os.environ.get("GOOGLE_SERVICES_SPI_KEY")
    if not api_key:
        raise SystemExit("Error: Set the GOOGLE_MAPS_API_KEY environment variable.")

    origin = "350 5th Ave, New York, NY 10118"
    destination = "JFK Airport, Queens, NY 11430"

    try:
        result = get_route_traffic(origin, destination, api_key)
        print(f"Route: {result.origin} -> {result.destination}")
        print(f"Distance: {result.distance_miles:.2f} miles ({result.distance_meters:,} m)")
        print(f"Travel Time (Live Traffic): {result.duration_with_traffic}")
        print(f"Baseline Time (No Traffic): {result.static_duration}")
        print(f"Estimated Traffic Delay:    {result.traffic_delay}")

        # Summarize polyline segment speed categories (NORMAL, SLOW, TRAFFIC_JAM)
        if result.speed_intervals:
            counts: dict[str, int] = {}
            for interval in result.speed_intervals:
                speed = interval.get("speed", "UNKNOWN")
                counts[speed] = counts.get(speed, 0) + 1
            print(f"Traffic Segments Breakdown: {counts}")

    except requests.HTTPError as err:
        print(f"HTTP Error {err.response.status_code}: {err.response.text}")
    except Exception as exc:
        print(f"Error: {exc}")
