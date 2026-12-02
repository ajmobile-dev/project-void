#!/python/.venv/bin/python
"""
Pan and tilt for Thingino cameras (Wyze Cam Pan and others with motors), through the camera's own web API.

The API, as the camera's web interface calls it (preview-motors.js, Thingino build 2026-08):
    GET /x/json-motor-params.cgi           {"steps_pan", "steps_tilt", "pos_0_x", "pos_0_y", "preview_control_mode"}
    GET /x/json-motor.cgi?d=j               position: {"message": {"xpos", "ypos"}}
    GET /x/json-motor.cgi?d=g&x=DX&y=DY     move by steps (x+ is right, y+ is up; on camera-1 y+ is DOWN: invert_tilt)
    GET /x/json-motor.cgi?d=x&x=X&y=Y       go to a position, in steps from 0
    GET /x/json-motor.cgi?d=r               recalibrate (the motors run to their ends), then the UI goes to pos_0
Every call needs the API key (made in the camera's web interface) or a session cookie. The CGIs read it from the
X-API-Key header or a ?token= parameter; this camera's web server drops the header, so the token parameter is what works.

    cam = ThinginoPTZ("camera-1", api_key)
    cam.look("left", 0.1)          # a tenth of the pan range
    cam.goto_fraction(0.5, 0.5)    # middle of both ranges
    cam.aim_at(900, 300, 1920, 1080)   # turn so that this pixel moves toward the middle of the picture

    cam = ThinginoPTZ.from_db("camera-1")     # host and key from feeds.home_rtsp_endpoints

    thingino_ptz.py camera-1 where | params | left 0.1 | goto 0.5 0.5 | center | home
        (key from feeds.home_rtsp_endpoints.api_key; THINGINO_API_KEY overrides it)

Author: Luther (Claude, Claude Code), 2026-12-01.
"""
from __future__ import annotations

import os
import sys
import time

import requests

DIRECTIONS = {"left": (-1, 0), "right": (1, 0), "up": (0, 1), "down": (0, -1),
              "up-left": (-1, 1), "up-right": (1, 1), "down-left": (-1, -1), "down-right": (1, -1)}


class ThinginoPTZ:
    def __init__(self, host: str, api_key: str, timeout: float = 5.0, scheme: str = "http", invert_tilt: bool = False):
        """invert_tilt: the motor's +y points DOWN on this camera; look/goto_fraction/aim_at then swap up and down.
        goto/move/position stay in the motor's own steps."""
        self.base = f"{scheme}://{host}"
        self.session = requests.Session()
        self.session.headers["X-API-Key"] = api_key
        self.timeout = timeout
        self.invert_tilt = invert_tilt
        self._params: dict | None = None

    @property
    def _up(self) -> int:
        """Motor y steps per step 'up': +1 normally, -1 when the tilt is inverted."""
        return -1 if self.invert_tilt else 1

    @classmethod
    def from_db(cls, name: str, dsn: str = "host=zeus user=void dbname=void connect_timeout=5") -> "ThinginoPTZ":
        """The camera's host (from its RTSP URL) and API key, from feeds.home_rtsp_endpoints."""
        from urllib.parse import urlsplit
        import psycopg
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("set default_transaction_read_only = on")
            row = conn.execute("select url, api_key, invert_tilt from feeds.home_rtsp_endpoints where name = %s",
                               (name,)).fetchone()
        if row is None:
            raise LookupError(f"no camera named {name!r} in feeds.home_rtsp_endpoints")
        url, key, invert_tilt = row
        if not key:
            raise PermissionError(f"{name}: no api_key in feeds.home_rtsp_endpoints")
        host = urlsplit(url).hostname if url else None
        return cls(host or name, os.environ.get("THINGINO_API_KEY") or key, invert_tilt=bool(invert_tilt))

    # ---- raw calls ------------------------------------------------------------------------------------------
    def _get(self, path: str, **query) -> dict:
        # The web CGIs (x/auth.sh) take the key from the X-API-Key header or a ?token= parameter; the camera's web
        # server does not pass the header through (tested 2026-12-01: header alone gives 401), so both are sent.
        query["token"] = self.session.headers["X-API-Key"]
        r = self.session.get(self.base + path, params=query, timeout=self.timeout)
        if r.status_code == 401:
            raise PermissionError(f"{self.base}: the camera refused the API key")
        r.raise_for_status()
        return r.json()

    def _motor(self, **query) -> dict:
        return self._get("/x/json-motor.cgi", **query).get("message") or {}

    # ---- what the camera knows ------------------------------------------------------------------------------
    def params(self, refresh: bool = False) -> dict:
        """Range and home position, in steps. Cached; refresh=True asks again."""
        if self._params is None or refresh:
            p = self._get("/x/json-motor-params.cgi")
            self._params = {k: int(float(p.get(k, 0) or 0)) for k in ("steps_pan", "steps_tilt", "pos_0_x", "pos_0_y")}
            self._params["preview_control_mode"] = p.get("preview_control_mode", "step")
        return self._params

    def position(self) -> tuple[int, int]:
        m = self._motor(d="j")
        return int(float(m["xpos"])), int(float(m["ypos"]))

    # ---- moving ---------------------------------------------------------------------------------------------
    def _clamp(self, x: float, y: float) -> tuple[int, int]:
        p = self.params()
        return (max(0, min(p["steps_pan"], round(x))), max(0, min(p["steps_tilt"], round(y))))

    def goto(self, x: float, y: float) -> tuple[int, int]:
        """Goes to a position in steps, kept inside the range. Returns the position asked for."""
        x, y = self._clamp(x, y)
        self._motor(d="x", x=x, y=y)
        return x, y

    def move(self, dx: float, dy: float) -> tuple[int, int]:
        """Moves by steps, kept inside the range (worked out from the current position)."""
        x, y = self.position()
        return self.goto(x + dx, y + dy)

    def goto_fraction(self, fx: float, fy: float) -> tuple[int, int]:
        """0..1 of each range: fy 0 is fully down and 1 fully up (also with invert_tilt); (0.5, 0.5) the middle."""
        p = self.params()
        fy = 1 - fy if self.invert_tilt else fy
        return self.goto(fx * p["steps_pan"], fy * p["steps_tilt"])

    def look(self, direction: str, amount: float = 0.1) -> tuple[int, int]:
        """'left', 'up-right' ...; amount is a share of the range (0.1 = a tenth)."""
        if direction not in DIRECTIONS:
            raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}")
        sx, sy = DIRECTIONS[direction]
        p = self.params()
        return self.move(sx * amount * p["steps_pan"], self._up * sy * amount * p["steps_tilt"])

    def center(self) -> tuple[int, int]:
        return self.goto_fraction(0.5, 0.5)

    def home(self, recalibrate: bool = False, settle_s: float = 0.8) -> tuple[int, int]:
        """Goes to the saved home position; recalibrate=True first runs the motors to their ends, as the UI does."""
        if recalibrate:
            self._motor(d="r")
            time.sleep(settle_s)
        p = self.params()
        return self.goto(p["pos_0_x"], p["pos_0_y"])

    # ---- pictures, and measuring how far the picture moves per step ----------------------------------------
    def snapshot(self, stream: int = 1):
        """The current picture as a BGR array: stream 0 is full size (/x/ch0.jpg), 1 the small one (/x/ch1.jpg)."""
        import cv2
        import numpy as np
        r = self.session.get(f"{self.base}/x/ch{stream}.jpg",
                             params={"token": self.session.headers["X-API-Key"]}, timeout=self.timeout)
        r.raise_for_status()
        if not r.headers.get("content-type", "").startswith("image/"):
            raise PermissionError(f"{self.base}: no picture (got {r.headers.get('content-type')})")
        return cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)

    def wait_until_still(self, timeout_s: float = 10.0, settle_s: float = 0.6) -> tuple[int, int]:
        """Polls the position until it stops changing, then waits for the picture to catch up."""
        # The reported position can reach the target before the motor does, so the daemon's busy flag
        # ("status": "1" while moving, see `motors -b`) is checked too.
        last, end = None, time.monotonic() + timeout_s
        while time.monotonic() < end:
            m = self._motor(d="j")
            pos, busy = (int(float(m["xpos"])), int(float(m["ypos"]))), str(m.get("status", "0")) != "0"
            if pos == last and not busy:
                break
            last = pos
            time.sleep(0.25)
        time.sleep(settle_s)
        return last

    def calibrate(self, steps_x: int = 120, steps_y: int = 60, stream: int = 1) -> dict:
        """Moves a little each way, measures how far the picture shifts, and comes back.

        Returns gains in steps per pixel of picture, signed, at the snapshot's width: to bring a point that is
        (ox, oy) pixels from the middle to the middle, move by (-ox * gain_x, -oy * gain_y).
        """
        import cv2
        import numpy as np

        def gray(img):
            return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)

        start = self.wait_until_still()
        out = {"start": start, "width": None, "height": None}
        for axis, dx, dy in (("x", steps_x, 0), ("y", 0, steps_y)):
            shifts = []
            for sign in (1, -1):
                self.goto(*start)
                self.wait_until_still()
                a = self.snapshot(stream)
                moved = self.goto(start[0] + sign * dx, start[1] + sign * dy)
                self.wait_until_still()
                b = self.snapshot(stream)
                win = cv2.createHanningWindow(a.shape[1::-1], cv2.CV_32F)
                (sx, sy), response = cv2.phaseCorrelate(gray(a), gray(b), win)
                real = (moved[0] - start[0]) if axis == "x" else (moved[1] - start[1])
                shift = sx if axis == "x" else sy
                shifts.append({"steps": real, "shift_px": round(shift, 1), "confidence": round(response, 3)})
            out["height"], out["width"] = a.shape[:2]
            good = [s for s in shifts if abs(s["shift_px"]) > 2 and s["steps"]]
            out[f"gain_{axis}"] = round(float(np.mean([s["steps"] / s["shift_px"] for s in good])), 4) if good else None
            out[f"moves_{axis}"] = shifts
        self.goto(*start)
        out["end"] = self.wait_until_still()
        return out

    def aim_with_gains(self, px: float, py: float, width: int, height: int, cal: dict,
                       deadband: float = 0.05) -> tuple[int, int] | None:
        """Like aim_at, but with gains measured by calibrate(); px/py may come from a picture of any size."""
        ox, oy = px / width - 0.5, py / height - 0.5
        if abs(ox) < deadband and abs(oy) < deadband:
            return None
        return self.move(-ox * cal["width"] * cal["gain_x"], -oy * cal["height"] * cal["gain_y"])

    def aim_at(self, px: float, py: float, width: int, height: int,
               hfov_deg: float = 100.0, vfov_deg: float = 56.0, pan_deg: float = 340.0, tilt_deg: float = 180.0,
               deadband: float = 0.05) -> tuple[int, int] | None:
        """Turns so that pixel (px, py) moves toward the middle of the picture. For following someone on screen.

        The field of view and the mechanical range are NOT read from the camera: the defaults are rough figures for a
        Wyze Cam Pan and must be measured on the real camera. Within `deadband` of the middle nothing moves (None).
        """
        ox, oy = px / width - 0.5, py / height - 0.5
        if abs(ox) < deadband and abs(oy) < deadband:
            return None
        p = self.params()
        dx = ox * hfov_deg * p["steps_pan"] / pan_deg
        dy = -oy * vfov_deg * p["steps_tilt"] / tilt_deg * self._up  # picture y grows downward; 'up' per invert_tilt
        return self.move(dx, dy)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    try:
        key = os.environ.get("THINGINO_API_KEY", "")
        cam = ThinginoPTZ(argv[0], key) if key else ThinginoPTZ.from_db(argv[0])
        return _run(cam, argv[1], [float(x) for x in argv[2:]])
    except (PermissionError, LookupError, requests.RequestException) as e:
        print(f"{type(e).__name__}: {e}")
        return 1


def _run(cam: ThinginoPTZ, cmd: str, rest: list[float]) -> int:
    if cmd == "where":
        print(cam.position())
    elif cmd == "params":
        print(cam.params())
    elif cmd in DIRECTIONS:
        print(cam.look(cmd, *(rest or [0.1])))
    elif cmd == "goto":
        print(cam.goto_fraction(*rest))
    elif cmd == "center":
        print(cam.center())
    elif cmd == "home":
        print(cam.home())
    else:
        print(f"unknown command {cmd!r}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
