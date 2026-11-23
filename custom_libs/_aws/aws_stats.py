#!/usr/bin/env python
from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from itertools import batched
import json
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

import boto3
from botocore.exceptions import ClientError

SPOT_ADVISOR_URL = "https://spot-bid-advisor.s3.amazonaws.com/spot-advisor-data.json"


def _fetch_spot_advisor(
    instance_type: str,
    product_description: str,
    timeout: float = 5.0,
) -> dict[str, dict[str, Any]]:
    """Fetch 30-day interruption tier and On-Demand savings % per region."""
    os_key = "Windows" if "Windows" in product_description else "Linux"
    try:
        with urlopen(SPOT_ADVISOR_URL, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (URLError, TimeoutError, json.JSONDecodeError):
        return {}

    range_labels = {r["index"]: r["label"] for r in payload.get("ranges", [])}
    out: dict[str, dict[str, Any]] = {}
    for region, os_map in payload.get("spot_advisor", {}).items():
        entry = os_map.get(os_key, {}).get(instance_type)
        if entry:
            out[region] = {
                "interruption_rate": range_labels.get(entry.get("r")),
                "savings_over_ondemand_pct": entry.get("s"),
            }
    return out


def _scan_region(
    region: str,
    instance_type: str,
    product_description: str,
    now: datetime,
    profile_name: str | None,
) -> list[dict[str, Any]]:
    """Query AZ offerings, ZoneId mappings, and current Spot prices for one region."""
    session = boto3.Session(profile_name=profile_name, region_name=region)
    ec2 = session.client("ec2")

    try:
        # 1. Check which AZs actually offer this instance type
        offerings_resp = ec2.describe_instance_type_offerings(
            LocationType="availability-zone",
            Filters=[{"Name": "instance-type", "Values": [instance_type]}],
        )
        offered_azs = sorted(
            o["Location"] for o in offerings_resp.get("InstanceTypeOfferings", [])
        )
        if not offered_azs:
            return []

        # 2. Map account-local ZoneName (eu-south-2a) -> physical ZoneId (eus2-az1)
        az_resp = ec2.describe_availability_zones(
            Filters=[
                {"Name": "state", "Values": ["available"]},
                {"Name": "zone-type", "Values": ["availability-zone"]},
            ]
        )
        zone_id_by_name = {
            az["ZoneName"]: az["ZoneId"]
            for az in az_resp.get("AvailabilityZones", [])
        }

        # 3. Fetch the exact current effective Spot price per AZ (StartTime == EndTime)
        latest_prices: dict[str, tuple[float, datetime]] = {}
        paginator = ec2.get_paginator("describe_spot_price_history")
        for page in paginator.paginate(
            InstanceTypes=[instance_type],
            ProductDescriptions=[product_description],
            StartTime=now,
            EndTime=now,
        ):
            for item in page.get("SpotPriceHistory", []):
                az_name = item["AvailabilityZone"]
                ts = item["Timestamp"]
                price = float(item["SpotPrice"])
                prev = latest_prices.get(az_name)
                if prev is None or ts > prev[1]:
                    latest_prices[az_name] = (price, ts)

    except ClientError:
        # Skip regions blocked by SCPs or opt-in restrictions
        return []

    rows: list[dict[str, Any]] = []
    for az_name in offered_azs:
        price_info = latest_prices.get(az_name)
        rows.append(
            {
                "instance_type": instance_type,
                "region": region,
                "availability_zone": az_name,
                "availability_zone_id": zone_id_by_name.get(az_name),
                "spot_price_usd": price_info[0] if price_info else None,
                "spot_price_timestamp": (
                    price_info[1].astimezone(timezone.utc).isoformat()
                    if price_info
                    else None
                ),
                "placement_score": None,
                "interruption_rate": None,
                "savings_over_ondemand_pct": None,
            }
        )
    return rows


def _fetch_placement_scores(
    regions: Sequence[str],
    instance_type: str,
    target_capacity: int,
    profile_name: str | None,
) -> dict[tuple[str, str], int]:
    """Fetch live 1-10 Spot Placement Scores per (Region, AvailabilityZoneId)."""
    session = boto3.Session(profile_name=profile_name, region_name="us-east-1")
    ec2 = session.client("ec2")
    scores: dict[tuple[str, str], int] = {}

    # GetSpotPlacementScores accepts at most 10 RegionNames per call
    for region_chunk in batched(regions, 10):
        next_token: str | None = None
        while True:
            kwargs: dict[str, Any] = {
                "InstanceTypes": [instance_type],
                "TargetCapacity": target_capacity,
                "SingleAvailabilityZone": True,
                "RegionNames": list(region_chunk),
                "MaxResults": 1000,
            }
            if next_token:
                kwargs["NextToken"] = next_token

            try:
                resp = ec2.get_spot_placement_scores(**kwargs)
            except ClientError:
                # Degrade gracefully on MaxConfigLimitExceeded or missing permission
                break

            for item in resp.get("SpotPlacementScores", []):
                az_id = item.get("AvailabilityZoneId")
                if az_id:
                    scores[(item["Region"], az_id)] = item["Score"]

            next_token = resp.get("NextToken")
            if not next_token:
                break

    return scores


def check_availability_pricing(
    instance_type: str,
    *,
    regions: Sequence[str] | None = None,
    target_capacity: int = 1,
    product_description: str = "Linux/UNIX",
    include_placement_scores: bool = True,
    include_advisor: bool = True,
    profile_name: str | None = None,
    max_workers: int = 12,
) -> list[dict[str, Any]]:
    """
    Return per-AZ Spot pricing, live placement scores, and interruption risk
    for an EC2 instance type, sorted by spot price descending.
    """
    now = datetime.now(timezone.utc)

    if regions is None:
        base_session = boto3.Session(profile_name=profile_name, region_name="us-east-1")
        ec2_global = base_session.client("ec2")
        target_regions = [
            r["RegionName"]
            for r in ec2_global.describe_regions(AllRegions=False)["Regions"]
        ]
    else:
        target_regions = list(dict.fromkeys(regions))

    rows: list[dict[str, Any]] = []
    advisor_data: dict[str, dict[str, Any]] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        advisor_future = (
            pool.submit(_fetch_spot_advisor, instance_type, product_description)
            if include_advisor
            else None
        )
        region_futures = [
            pool.submit(
                _scan_region, r, instance_type, product_description, now, profile_name
            )
            for r in target_regions
        ]

        for fut in as_completed(region_futures):
            rows.extend(fut.result())

        if advisor_future is not None:
            advisor_data = advisor_future.result()

    if not rows:
        return []

    # Score only regions that actually offer the instance type to preserve API quota
    if include_placement_scores:
        offering_regions = sorted({row["region"] for row in rows})
        scores = _fetch_placement_scores(
            offering_regions, instance_type, target_capacity, profile_name
        )
        for row in rows:
            az_id = row["availability_zone_id"]
            if az_id:
                row["placement_score"] = scores.get((row["region"], az_id))

    if advisor_data:
        for row in rows:
            adv = advisor_data.get(row["region"])
            if adv:
                row["interruption_rate"] = adv["interruption_rate"]
                row["savings_over_ondemand_pct"] = adv["savings_over_ondemand_pct"]

    # Sort by spot_price_usd descending; AZs without Spot pricing (None) go last
    rows.sort(
        key=lambda r: (
            r["spot_price_usd"] is not None,
            r["spot_price_usd"] if r["spot_price_usd"] is not None else -1.0,
            r["placement_score"] if r["placement_score"] is not None else -1,
        ),
        reverse=True,
    )
    return rows


if __name__ == "__main__":
    results = check_availability_pricing("g7e.2xlarge",regions=["eu-south-2"], target_capacity=3 )
    for row in results:
        print(row)