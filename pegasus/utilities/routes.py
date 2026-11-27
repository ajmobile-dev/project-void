"""RoutesService: driving time and live traffic between two places (Google Routes API v2).

Pegasus service 4 (Routes and traffic). Replaces custom_libs/google_routes_call.py;
durations are returned as seconds and minutes instead of timedelta objects.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

from datetime import datetime, timezone

from pegasus.common import BeckService, expose, service_method

from .google_keys import google_key

URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
FIELDS = "routes.distanceMeters,routes.duration,routes.staticDuration,routes.travelAdvisory.speedReadingIntervals," \
         "routes.polyline.encodedPolyline"


def seconds(google_duration: str) -> float:
    return float(google_duration.rstrip("s"))


def summarize_route(origin: str, destination: str, route: dict) -> dict:
    with_traffic = seconds(route["duration"])
    static = seconds(route["staticDuration"])
    speeds: dict[str, int] = {}
    for interval in route.get("travelAdvisory", {}).get("speedReadingIntervals", []):
        key = interval.get("speed", "UNKNOWN")
        speeds[key] = speeds.get(key, 0) + 1
    return {
        "origin": origin,
        "destination": destination,
        "distance_meters": route["distanceMeters"],
        "distance_miles": round(route["distanceMeters"] * 0.000621371, 2),
        "duration_s": with_traffic,
        "duration_min": round(with_traffic / 60, 1),
        "no_traffic_duration_min": round(static / 60, 1),
        "traffic_delay_min": round(max(0.0, with_traffic - static) / 60, 1),
        "segments_by_speed": speeds,
    }


@expose
class RoutesService(BeckService):
    object_id = "pegasus.routes"

    @service_method
    def drive(self, origin: str, destination: str, departure_iso: str | None = None,
              optimal: bool = True) -> dict:
        """Driving distance, time with traffic and delay; departure_iso for a future departure."""
        import requests

        payload = {"origin": {"address": origin}, "destination": {"address": destination}, "travelMode": "DRIVE",
                   "routingPreference": "TRAFFIC_AWARE_OPTIMAL" if optimal else "TRAFFIC_AWARE",
                   "extraComputations": ["TRAFFIC_ON_POLYLINE"]}
        if departure_iso:
            dt = datetime.fromisoformat(departure_iso)
            dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            payload["departureTime"] = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        resp = requests.post(URL, json=payload, timeout=10, headers={
            "Content-Type": "application/json", "X-Goog-Api-Key": google_key(), "X-Goog-FieldMask": FIELDS})
        resp.raise_for_status()
        routes = resp.json().get("routes", [])
        if not routes:
            raise ValueError(f"[not_found] no route between {origin!r} and {destination!r}")
        return summarize_route(origin, destination, routes[0])
