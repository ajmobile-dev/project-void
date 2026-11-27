"""CameraService: find cameras, take snapshots, record short clips, RTSP/NVR and NYC traffic cameras.

Pegasus service 10 (Cameras and vision), as request/response calls instead of
live viewer windows. Consolidates custom_libs/cctv_cams.py, _amcrest_cams.py,
rtsp_services.py, rtsp_utils.py and the bin scripts stream.rtsp, rtsp.view,
stream_webcam, video_stream, video_stream_headless, gst_fedora_devices.py,
c922_secure_record.py and image_capture. webcam_discovery.py,
_webcam_utils*.py and webcam_server stay in place for the Delores UI.

Security: bin/stream.rtsp had the NVR's admin password in the source (Jira
DEL-12). Camera URLs now come only from the environment:
``PEGASUS_CAMERA_<NAME>_URL`` (e.g. PEGASUS_CAMERA_NVR_URL=rtsp://user:pass@nvr:554/...).
The old password is still in git history (branch version-1) and must be rotated.
Snapshots are JPEG bytes in serpent's base64 form; URLs are never returned
with credentials in them.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import os
import re
import time
from urllib.parse import urlsplit, urlunsplit

from pegasus.common import BeckService, expose, paths, service_method, wrap_bytes

SYSFS = "/sys/class/video4linux"
NYC_CAMERAS_URL = "https://webcams.nyctmc.org/api/cameras"


def redact(url: str) -> str:
    parts = urlsplit(url)
    if parts.password or parts.username:
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, f"***@{host}", parts.path, parts.query, ""))
    return url


def configured_cameras() -> dict[str, str]:
    """Named network cameras from PEGASUS_CAMERA_<NAME>_URL variables."""
    out = {}
    for key, value in os.environ.items():
        m = re.fullmatch(r"PEGASUS_CAMERA_([A-Z0-9_]+)_URL", key)
        if m and value:
            out[m.group(1).lower()] = value
    return out


def list_v4l_devices(root: str = SYSFS) -> list[dict]:
    """video4linux nodes with their friendly names (lowest node per device is the capture node)."""
    if not os.path.isdir(root):
        return []
    rows = []
    for node in sorted(os.listdir(root)):
        name_file = os.path.join(root, node, "name")
        m = re.search(r"video(\d+)", node)
        if m and os.path.exists(name_file):
            with open(name_file, encoding="utf-8", errors="replace") as fh:
                rows.append({"device": f"/dev/{node}", "index": int(m.group(1)), "name": fh.read().strip()})
    by_name: dict[str, dict] = {}
    for r in rows:
        if r["name"] not in by_name or r["index"] < by_name[r["name"]]["index"]:
            by_name[r["name"]] = r
    return sorted(by_name.values(), key=lambda r: r["index"])


@expose
class CameraService(BeckService):
    object_id = "pegasus.cameras"
    tier = "media"

    def _source(self, camera: str | int):
        """A V4L index, a device name keyword, or a configured network camera name."""
        if isinstance(camera, int) or str(camera).isdigit():
            return int(camera)
        named = configured_cameras()
        if str(camera).lower() in named:
            return named[str(camera).lower()]
        for dev in list_v4l_devices():
            if str(camera).lower() in dev["name"].lower():
                return dev["index"]
        raise ValueError(f"[not_found] camera {camera!r}")

    @service_method
    def list_cameras(self) -> dict:
        """Local USB/V4L cameras and configured network cameras (credentials hidden)."""
        return {"local": list_v4l_devices(),
                "network": {name: redact(url) for name, url in configured_cameras().items()}}

    @service_method
    def snapshot(self, camera: str | int = 0, width: int = 0, jpeg_quality: int = 85, warmup_frames: int = 5) -> dict:
        """One JPEG frame from a local camera (index or name) or a configured RTSP camera."""
        import cv2

        cap = cv2.VideoCapture(self._source(camera))
        try:
            if not cap.isOpened():
                raise ConnectionError(f"[unreachable] camera {camera!r}")
            frame = None
            for _ in range(max(1, warmup_frames)):
                ok, frame = cap.read()
            if frame is None or not ok:
                raise ConnectionError(f"[no_frame] camera {camera!r}")
            if width and frame.shape[1] > width:
                frame = cv2.resize(frame, (width, int(frame.shape[0] * width / frame.shape[1])))
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
            return {"camera": str(camera), "width": frame.shape[1], "height": frame.shape[0],
                    "taken_at": time.time(), "jpeg": wrap_bytes(buf.tobytes())}
        finally:
            cap.release()

    @service_method
    def record(self, camera: str | int, seconds: float, output_file: str, fps: float = 0.0) -> dict:
        """Record a short MP4 clip to a file under the data root (c922_secure_record / video_stream)."""
        import cv2

        if not 0 < seconds <= 600:
            raise ValueError("[bad_argument] seconds must be between 0 and 600")
        cap = cv2.VideoCapture(self._source(camera))
        target = paths.resolve(output_file)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if not cap.isOpened():
                raise ConnectionError(f"[unreachable] camera {camera!r}")
            rate = fps or cap.get(cv2.CAP_PROP_FPS) or 30.0
            w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            out = cv2.VideoWriter(str(target), cv2.VideoWriter_fourcc(*"mp4v"), rate, (w, h))
            frames, end = 0, time.time() + seconds
            while time.time() < end:
                ok, frame = cap.read()
                if not ok:
                    break
                out.write(frame)
                frames += 1
            out.release()
        finally:
            cap.release()
        return {"output_file": str(target), "frames": frames, "fps": rate, "width": w, "height": h}

    @service_method
    def nyc_traffic_cameras(self, borough: str = "", limit: int = 50) -> list[dict]:
        """New York City DOT traffic cameras (webcams.nyctmc.org), optionally filtered by area."""
        import requests

        resp = requests.get(NYC_CAMERAS_URL, timeout=15)
        resp.raise_for_status()
        rows = resp.json()
        if borough:
            rows = [r for r in rows if borough.lower() in str(r.get("area", "")).lower()]
        keep = ("id", "name", "area", "latitude", "longitude", "imageUrl", "isOnline")
        return [{k: r.get(k) for k in keep} for r in rows[:limit]]

    @service_method
    def nyc_traffic_snapshot(self, camera_id: str) -> dict:
        """Current JPEG from one NYC traffic camera."""
        import requests

        resp = requests.get(f"{NYC_CAMERAS_URL}/{camera_id}/image", timeout=15)
        resp.raise_for_status()
        return {"camera_id": camera_id, "jpeg": wrap_bytes(resp.content), "taken_at": time.time()}
