"""AwsService: EC2 instances, spot capacity and pricing, costs and image import.

Pegasus service 9 (AWS cloud operations). Consolidates custom_libs/aws_instances.py,
_aws_libs.py, _aws_file_utils.py, _aws/aws_stats.py, _aws/ec2manager.py and the
bin scripts ec2.status, ec2.power-on/off, _ec2., _ec2.get-type, _ec2.set-type,
_ec2.lsblk, _ec2.pricing-type, ec2.bill, ec2.check-availablilty,
ec2-create-spot.instance, ec2_fleet_main.py and export.img2aws.

Safety: Pegasus rated start/stop/resize as destructive. Every method that
changes or creates resources needs ``confirm=True`` and otherwise returns
the plan without doing anything.

Bugs fixed:
* ec2-create-spot.instance passed ``os.getenv("AWS_SECRET_ACCESS_KEY")`` as
  the EC2 key-pair name, sending the secret key in an API request. The key
  pair now comes from the ``key_name`` argument or ``PEGASUS_EC2_KEY_NAME``.
* aws_instances.py looked names up in eu-south-2 (at import time) while the
  scripts acted in us-east-2, so a name could resolve to an ID the target
  region did not have. Lookups and actions now use the same region.
* export.img2aws registered the AMI with a fixed 30 GiB root volume, which
  fails when the snapshot is larger.
* ec2manager.create_fleet hard-coded one snapshot, security group and key;
  launch_spot takes them as arguments.
* _ec2.set-type printed the uptime and never changed the type (the change
  code lived in the file named "_ec2."); change_type does the change.

Region: the ``region`` argument, else PEGASUS_AWS_REGION, else
AWS_DEFAULT_REGION, else us-east-2.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import batched
from typing import Any
from urllib.request import urlopen

from pegasus.common import BeckService, expose, paths, service_method
from pegasus.common.jobs import JobRunner

SPOT_ADVISOR_URL = "https://spot-bid-advisor.s3.amazonaws.com/spot-advisor-data.json"
NVME_BOOTSTRAP_USER_DATA = """#!/bin/bash
set -euxo pipefail
NVME_DEV=""
for model_file in /sys/block/nvme*/device/model; do
  if grep -q "Amazon EC2 NVMe Instance Storage" "$model_file" 2>/dev/null; then
    NVME_DEV="/dev/$(basename "$(dirname "$(dirname "$model_file")")")"
    break
  fi
done
if [ -n "$NVME_DEV" ]; then
  if command -v mkfs.xfs >/dev/null 2>&1; then mkfs.xfs -f "$NVME_DEV"; else mkfs.ext4 -F "$NVME_DEV"; fi
  mkdir -p /mnt/nvme
  mount -o noatime,discard "$NVME_DEV" /mnt/nvme
  chown fedora:fedora /mnt/nvme
fi
"""


def default_region(region: str | None = None) -> str:
    return region or os.environ.get("PEGASUS_AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-2"


def summarize_instance(inst: dict) -> dict:
    tags = {t["Key"]: t["Value"] for t in inst.get("Tags", [])}
    launch = inst.get("LaunchTime")
    return {
        "name": tags.get("Name"),
        "instance_id": inst["InstanceId"],
        "type": inst.get("InstanceType"),
        "state": inst.get("State", {}).get("Name"),
        "lifecycle": inst.get("InstanceLifecycle", "on-demand"),
        "availability_zone": inst.get("Placement", {}).get("AvailabilityZone"),
        "public_ip": inst.get("PublicIpAddress"),
        "private_ip": inst.get("PrivateIpAddress"),
        "launch_time": launch.isoformat() if hasattr(launch, "isoformat") else launch,
        "block_devices": [{"device": m.get("DeviceName"), "volume_id": m.get("Ebs", {}).get("VolumeId")}
                          for m in inst.get("BlockDeviceMappings", [])],
    }


def sg_allows_ssh(sg: dict) -> bool:
    for perm in sg.get("IpPermissions", []):
        proto = str(perm.get("IpProtocol", ""))
        lo, hi = perm.get("FromPort"), perm.get("ToPort")
        if proto == "-1" or (proto == "tcp" and lo is not None and hi is not None and lo <= 22 <= hi):
            if perm.get("IpRanges") or perm.get("Ipv6Ranges"):
                return True
    return False


def _plan(action: str, **details) -> dict:
    return {"done": False, "action": action, "needs": "confirm=True", **details}


@expose
class AwsService(BeckService):
    object_id = "pegasus.aws"

    def __init__(self) -> None:
        super().__init__()
        self._jobs = JobRunner(max_concurrent=1)

    @staticmethod
    def _ec2(region: str | None = None):
        import boto3

        return boto3.client("ec2", region_name=default_region(region))

    def _resolve(self, name_or_id: str, region: str | None) -> dict:
        ec2 = self._ec2(region)
        if name_or_id.startswith("i-"):
            res = ec2.describe_instances(InstanceIds=[name_or_id])["Reservations"]
        else:
            res = ec2.describe_instances(Filters=[{"Name": "tag:Name", "Values": [name_or_id]}])["Reservations"]
        insts = [i for r in res for i in r["Instances"] if i.get("State", {}).get("Name") != "terminated"]
        if len(insts) != 1:
            raise ValueError(f"[not_found] {len(insts)} instances match {name_or_id!r} in {default_region(region)}")
        return insts[0]

    # ---- read ----------------------------------------------------------------
    @service_method
    def instances(self, region: str | None = None) -> list[dict]:
        """All non-terminated instances in a region with name, type, state, IPs and disks."""
        out = []
        for page in self._ec2(region).get_paginator("describe_instances").paginate():
            for res in page["Reservations"]:
                out.extend(summarize_instance(i) for i in res["Instances"] if i["State"]["Name"] != "terminated")
        return out

    @service_method
    def status(self, name_or_id: str, region: str | None = None) -> dict:
        """One instance: state, type, lifecycle (spot/on-demand), IPs, uptime and disks."""
        info = summarize_instance(self._resolve(name_or_id, region))
        if info["state"] == "running" and info["launch_time"]:
            up = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(info["launch_time"])
            info["uptime"] = str(up).split(".")[0]
        return info

    @service_method
    def month_to_date_cost(self) -> dict:
        """Month-to-date unblended cost from Cost Explorer (ec2.bill)."""
        import boto3

        end = dt.date.today() + dt.timedelta(days=1)
        start = dt.date.today().replace(day=1)
        resp = boto3.client("ce", region_name="us-east-1").get_cost_and_usage(
            TimePeriod={"Start": start.isoformat(), "End": end.isoformat()}, Granularity="MONTHLY",
            Metrics=["UnblendedCost"])
        total = sum(float(r["Total"]["UnblendedCost"]["Amount"]) for r in resp["ResultsByTime"])
        unit = resp["ResultsByTime"][0]["Total"]["UnblendedCost"]["Unit"] if resp["ResultsByTime"] else "USD"
        return {"start": start.isoformat(), "through": dt.date.today().isoformat(), "amount": round(total, 2),
                "unit": unit}

    @service_method
    def network_ids(self, region: str | None = None) -> dict:
        """VPCs, subnets, security groups (flagged if SSH is open) and key pairs."""
        ec2 = self._ec2(region)
        return {
            "region": default_region(region),
            "vpcs": [{"vpc_id": v["VpcId"], "default": v.get("IsDefault", False), "cidr": v.get("CidrBlock")}
                     for v in ec2.describe_vpcs().get("Vpcs", [])],
            "subnets": [{"subnet_id": s["SubnetId"], "vpc_id": s["VpcId"], "az": s["AvailabilityZone"]}
                        for s in ec2.describe_subnets().get("Subnets", [])],
            "security_groups": [{"group_id": g["GroupId"], "name": g.get("GroupName"), "vpc_id": g.get("VpcId"),
                                 "ssh_open": sg_allows_ssh(g)}
                                for g in ec2.describe_security_groups().get("SecurityGroups", [])],
            "key_pairs": [k["KeyName"] for k in ec2.describe_key_pairs().get("KeyPairs", [])],
        }

    @service_method
    def spot_availability(self, instance_type: str, regions: list[str] | None = None, target_capacity: int = 1,
                          product: str = "Linux/UNIX", placement_scores: bool = True,
                          advisor: bool = True) -> list[dict]:
        """Per-AZ spot price, placement score (1-10) and interruption rate, cheapest first (aws_stats)."""
        import boto3
        from botocore.exceptions import ClientError

        now = dt.datetime.now(dt.timezone.utc)
        if regions is None:
            regions = [r["RegionName"] for r in boto3.client("ec2", region_name="us-east-1")
                       .describe_regions(AllRegions=False)["Regions"]]

        def scan(region: str) -> list[dict]:
            ec2 = boto3.client("ec2", region_name=region)
            try:
                azs = sorted(o["Location"] for o in ec2.describe_instance_type_offerings(
                    LocationType="availability-zone",
                    Filters=[{"Name": "instance-type", "Values": [instance_type]}])["InstanceTypeOfferings"])
                if not azs:
                    return []
                zone_ids = {z["ZoneName"]: z["ZoneId"] for z in ec2.describe_availability_zones()["AvailabilityZones"]}
                prices: dict[str, tuple[float, Any]] = {}
                for page in ec2.get_paginator("describe_spot_price_history").paginate(
                        InstanceTypes=[instance_type], ProductDescriptions=[product], StartTime=now, EndTime=now):
                    for item in page["SpotPriceHistory"]:
                        az, ts = item["AvailabilityZone"], item["Timestamp"]
                        if az not in prices or ts > prices[az][1]:
                            prices[az] = (float(item["SpotPrice"]), ts)
            except ClientError:
                return []
            return [{"instance_type": instance_type, "region": region, "availability_zone": az,
                     "availability_zone_id": zone_ids.get(az),
                     "spot_price_usd": prices[az][0] if az in prices else None,
                     "placement_score": None, "interruption_rate": None, "savings_over_ondemand_pct": None}
                    for az in azs]

        rows: list[dict] = []
        with ThreadPoolExecutor(max_workers=12) as pool:
            for fut in as_completed([pool.submit(scan, r) for r in dict.fromkeys(regions)]):
                rows.extend(fut.result())
        if rows and placement_scores:
            ec2 = boto3.client("ec2", region_name="us-east-1")
            scores: dict[tuple, int] = {}
            for chunk in batched(sorted({r["region"] for r in rows}), 10):
                try:
                    resp = ec2.get_spot_placement_scores(InstanceTypes=[instance_type], TargetCapacity=target_capacity,
                                                         SingleAvailabilityZone=True, RegionNames=list(chunk))
                except ClientError:
                    continue
                for s in resp.get("SpotPlacementScores", []):
                    scores[(s["Region"], s.get("AvailabilityZoneId"))] = s["Score"]
            for r in rows:
                r["placement_score"] = scores.get((r["region"], r["availability_zone_id"]))
        if rows and advisor:
            try:
                with urlopen(SPOT_ADVISOR_URL, timeout=5) as resp:
                    data = json.loads(resp.read().decode())
                labels = {x["index"]: x["label"] for x in data.get("ranges", [])}
                os_key = "Windows" if "Windows" in product else "Linux"
                for r in rows:
                    entry = data.get("spot_advisor", {}).get(r["region"], {}).get(os_key, {}).get(instance_type)
                    if entry:
                        r["interruption_rate"] = labels.get(entry.get("r"))
                        r["savings_over_ondemand_pct"] = entry.get("s")
            except Exception:  # advisor data is optional
                pass
        return sorted(rows, key=lambda r: (r["spot_price_usd"] is None, r["spot_price_usd"] or 0.0))

    # ---- change (confirm=True required) -----------------------------------------
    @service_method
    def start(self, name_or_id: str, region: str | None = None, confirm: bool = False, wait: bool = True) -> dict:
        """Start an instance (ec2.power-on)."""
        inst = self._resolve(name_or_id, region)
        if not confirm:
            return _plan("start", instance_id=inst["InstanceId"], state=inst["State"]["Name"])
        ec2 = self._ec2(region)
        ec2.start_instances(InstanceIds=[inst["InstanceId"]])
        if wait:
            ec2.get_waiter("instance_running").wait(InstanceIds=[inst["InstanceId"]])
        return {"done": True, **self.status(inst["InstanceId"], region)}

    @service_method
    def stop(self, name_or_id: str, region: str | None = None, confirm: bool = False, wait: bool = True) -> dict:
        """Stop an instance (ec2.power-off)."""
        inst = self._resolve(name_or_id, region)
        if not confirm:
            return _plan("stop", instance_id=inst["InstanceId"], state=inst["State"]["Name"])
        ec2 = self._ec2(region)
        ec2.stop_instances(InstanceIds=[inst["InstanceId"]])
        if wait:
            ec2.get_waiter("instance_stopped").wait(InstanceIds=[inst["InstanceId"]])
        return {"done": True, **self.status(inst["InstanceId"], region)}

    @service_method
    def change_type(self, name_or_id: str, new_type: str, region: str | None = None, confirm: bool = False,
                    start_after: bool = False) -> dict:
        """Stop (if needed), change the instance type, optionally start again."""
        inst = self._resolve(name_or_id, region)
        if not confirm:
            return _plan("change_type", instance_id=inst["InstanceId"], from_type=inst["InstanceType"],
                         to_type=new_type, state=inst["State"]["Name"])
        ec2 = self._ec2(region)
        iid = inst["InstanceId"]
        if inst["State"]["Name"] != "stopped":
            ec2.stop_instances(InstanceIds=[iid])
            ec2.get_waiter("instance_stopped").wait(InstanceIds=[iid])
        ec2.modify_instance_attribute(InstanceId=iid, InstanceType={"Value": new_type})
        if start_after:
            ec2.start_instances(InstanceIds=[iid])
            ec2.get_waiter("instance_running").wait(InstanceIds=[iid])
        return {"done": True, **self.status(iid, region)}

    @service_method
    def launch_spot(self, ami_id: str, instance_type: str, name: str, key_name: str | None = None,
                    count: int = 1, region: str | None = None, root_volume_gb: int | None = None,
                    security_group_id: str | None = None, subnet_id: str | None = None,
                    mount_nvme: bool = True, confirm: bool = False, wait: bool = True) -> dict:
        """Launch one-time spot instance(s); picks an SSH-open security group in the default VPC if none given."""
        key = key_name or os.environ.get("PEGASUS_EC2_KEY_NAME")
        if not key:
            raise ValueError("[missing_key_pair] pass key_name or set PEGASUS_EC2_KEY_NAME (a key pair NAME)")
        ec2 = self._ec2(region)
        warnings = []
        sg = security_group_id
        if not sg:
            vpcs = ec2.describe_vpcs(Filters=[{"Name": "is-default", "Values": ["true"]}]).get("Vpcs", [])
            if subnet_id:
                vpc_id = ec2.describe_subnets(SubnetIds=[subnet_id])["Subnets"][0]["VpcId"]
            else:
                vpc_id = vpcs[0]["VpcId"] if vpcs else None
            groups = ec2.describe_security_groups(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}])["SecurityGroups"] \
                if vpc_id else []
            sg = next((g["GroupId"] for g in groups if sg_allows_ssh(g)), None)
            if not sg:
                warnings.append("no security group with port 22 open; AWS will attach the VPC default group")
        params: dict[str, Any] = {
            "ImageId": ami_id, "InstanceType": instance_type, "MinCount": count, "MaxCount": count, "KeyName": key,
            "InstanceMarketOptions": {"MarketType": "spot", "SpotOptions": {"SpotInstanceType": "one-time"}},
            "TagSpecifications": [{"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": name}]}],
        }
        if mount_nvme:
            params["UserData"] = NVME_BOOTSTRAP_USER_DATA
        if sg:
            params["SecurityGroupIds"] = [sg]
        if subnet_id:
            params["SubnetId"] = subnet_id
        if root_volume_gb:
            params["BlockDeviceMappings"] = [{"DeviceName": "/dev/sda1", "Ebs": {
                "VolumeSize": int(root_volume_gb), "VolumeType": "gp3", "Iops": 3000, "Throughput": 250,
                "DeleteOnTermination": True}}]
        if not confirm:
            shown = {k: v for k, v in params.items() if k != "UserData"}
            return _plan("launch_spot", region=default_region(region), params=shown, warnings=warnings)
        ids = [i["InstanceId"] for i in ec2.run_instances(**params)["Instances"]]
        if wait:
            ec2.get_waiter("instance_running").wait(InstanceIds=ids)
        return {"done": True, "instances": [self.status(i, region) for i in ids], "warnings": warnings}

    @service_method
    def import_image(self, image_xz: str, ami_name: str, region: str | None = None, root_volume_gb: int = 30,
                     description: str = "", confirm: bool = False) -> dict:
        """Upload a raw .xz disk image as an EBS snapshot and register an AMI (export.img2aws).

        Runs as a background job; poll job_status(job_id).
        """
        src = paths.resolve(image_xz, must_exist=True)
        if not confirm:
            return _plan("import_image", image=str(src), ami_name=ami_name, region=default_region(region))
        return self._jobs.start("import_image", lambda: _import_image(str(src), ami_name, default_region(region),
                                                                      root_volume_gb, description))

    @service_method
    def job_status(self, job_id: str) -> dict:
        return self._jobs.status(job_id)


def _import_image(path: str, ami_name: str, region: str, root_gb: int, description: str) -> dict:
    import base64
    import hashlib
    import lzma
    import subprocess
    from concurrent.futures import FIRST_COMPLETED, wait

    import boto3
    from botocore.config import Config

    block = 512 * 1024
    zero = b"\x00" * block
    workers = 16
    out = subprocess.check_output(["xz", "--robot", "-l", path], text=True)
    raw = next(int(line.split("\t")[4]) for line in out.splitlines() if line.startswith("totals"))
    snap_gib = max(8, math.ceil(raw / 1024 ** 3))
    cfg = Config(max_pool_connections=workers * 2, retries={"max_attempts": 10, "mode": "standard"})
    ebs = boto3.client("ebs", region_name=region, config=cfg)
    ec2 = boto3.client("ec2", region_name=region, config=cfg)
    snap = ebs.start_snapshot(VolumeSize=snap_gib, Description=description or ami_name)["SnapshotId"]

    def put(idx: int, data: bytes) -> None:
        ebs.put_snapshot_block(SnapshotId=snap, BlockIndex=idx, BlockData=data, DataLength=block,
                               Checksum=base64.b64encode(hashlib.sha256(data).digest()).decode(),
                               ChecksumAlgorithm="SHA256")

    uploaded, pending = 0, set()
    with lzma.open(path, "rb") as fh, ThreadPoolExecutor(max_workers=workers) as pool:
        idx = 0
        while chunk := fh.read(block):
            chunk = chunk.ljust(block, b"\x00")
            if chunk != zero:
                pending.add(pool.submit(put, idx, chunk))
                uploaded += 1
                if len(pending) >= workers * 2:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for f in done:
                        f.result()
            idx += 1
        for f in pending:
            f.result()
    ebs.complete_snapshot(SnapshotId=snap, ChangedBlocksCount=uploaded)
    ec2.get_waiter("snapshot_completed").wait(SnapshotIds=[snap])
    ami = ec2.register_image(
        Name=ami_name, Description=description or ami_name, Architecture="x86_64", VirtualizationType="hvm",
        RootDeviceName="/dev/sda1", EnaSupport=True, SriovNetSupport="simple", BootMode="uefi-preferred",
        ImdsSupport="v2.0", BlockDeviceMappings=[{"DeviceName": "/dev/sda1", "Ebs": {
            "SnapshotId": snap, "VolumeSize": max(root_gb, snap_gib), "VolumeType": "gp3", "Iops": 3000,
            "Throughput": 250, "DeleteOnTermination": True}}])["ImageId"]
    return {"snapshot_id": snap, "ami_id": ami, "blocks_uploaded": uploaded, "snapshot_gib": snap_gib}
