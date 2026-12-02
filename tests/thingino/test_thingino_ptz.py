"""ThinginoPTZ against a stand-in that answers like the camera's /x/json-motor*.cgi (no real camera moves)."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, "/python/custom_libs")
from thingino_ptz import ThinginoPTZ  # noqa: E402

KEY = "test-key"


class FakeCamera(BaseHTTPRequestHandler):
    state = {"x": 1000, "y": 300}
    params = {"steps_pan": "2540", "steps_tilt": "720", "pos_0_x": "1270", "pos_0_y": "360", "preview_control_mode": "step"}
    calls: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        FakeCamera.calls.append((u.path, q))
        if q.get("token") != KEY:
            return self._send(401, {"error": "Authentication required. Use session cookie or X-API-Key header"})
        if u.path == "/x/json-motor-params.cgi":
            return self._send(200, FakeCamera.params)
        if u.path == "/x/json-motor.cgi":
            s = FakeCamera.state
            if q.get("d") == "g":
                s["x"] += float(q["x"])
                s["y"] += float(q["y"])
            elif q.get("d") == "x":
                s["x"], s["y"] = float(q["x"]), float(q["y"])
            elif q.get("d") == "r":
                s["x"], s["y"] = 0, 0
            return self._send(200, {"message": {"xpos": str(int(s["x"])), "ypos": str(int(s["y"]))}})
        self._send(404, {})


@pytest.fixture()
def cam():
    FakeCamera.state = {"x": 1000, "y": 300}
    FakeCamera.calls = []
    srv = HTTPServer(("127.0.0.1", 0), FakeCamera)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield ThinginoPTZ(f"127.0.0.1:{srv.server_port}", KEY)
    srv.shutdown()


def test_params_and_position(cam):
    assert cam.params()["steps_pan"] == 2540
    assert cam.position() == (1000, 300)


def test_wrong_key_is_refused(cam):
    cam.session.headers["X-API-Key"] = "wrong"
    with pytest.raises(PermissionError):
        cam.position()


def test_look_left_moves_a_tenth_of_the_range(cam):
    assert cam.look("left", 0.1) == (746, 300)


def test_up_is_positive_y(cam):
    assert cam.look("up", 0.25) == (1000, 480)


def test_never_past_the_ends(cam):
    assert cam.goto(99999, -50) == (2540, 0)
    assert cam.look("right", 5) == (2540, 0)


def test_center_and_home(cam):
    assert cam.center() == (1270, 360)
    FakeCamera.state = {"x": 5, "y": 5}
    assert cam.home(recalibrate=True, settle_s=0) == (1270, 360)
    assert ("/x/json-motor.cgi", {"d": "r", "token": KEY}) in FakeCamera.calls


def test_key_is_sent_as_token_parameter(cam):
    # the camera's web server drops the X-API-Key header; its CGIs also read ?token=
    cam.position()
    assert FakeCamera.calls[-1][1].get("token") == KEY


def test_aim_at_turns_toward_the_face(cam):
    # a face at the right edge, upper third: the camera turns right and up
    x, y = cam.aim_at(1800, 200, 1920, 1080)
    assert x > 1000 and y > 300


def test_aim_at_leaves_a_centred_face_alone(cam):
    assert cam.aim_at(970, 545, 1920, 1080) is None
    assert all(q.get("d") not in ("g", "x") for _, q in FakeCamera.calls)


def test_invert_tilt_swaps_up_and_down(cam):
    cam.invert_tilt = True
    assert cam.look("up", 0.25) == (1000, 120)          # 'up' now lowers the motor's y
    assert cam.look("down", 0.25) == (1000, 300)
    assert cam.goto_fraction(0.5, 1.0) == (1270, 0)     # fully up = motor y 0 on this camera
    assert cam.look("left", 0.1)[1] == 0                # pan is unaffected


def test_invert_tilt_flips_fov_aiming(cam):
    cam.invert_tilt = True
    x, y = cam.aim_at(1800, 200, 1920, 1080)            # a point up and to the right
    assert x > 1000 and y < 300                         # turns right, and 'up' is lower motor y


def test_bad_direction(cam):
    with pytest.raises(ValueError):
        cam.look("sideways")
