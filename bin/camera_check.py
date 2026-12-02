#!/python/.venv/bin/python
"""
How well do the security cameras deliver? For each channel of the recorder (Amcrest/Dahua RTSP): time to the first frame,
resolution, frames per second, gaps, all cameras at once, one picture each, and face ID on the pictures.

    camera_check.py                       asks for the login; the password is not shown, stored or logged
    camera_check.py --live 4              face ID on camera 4 for a minute: who is seen, how sure, how big the face is
    camera_check.py --template 'x{ch}_{sub}.mp4'     any other source, for testing
    camera_check.py --db                  every camera in feeds.home_rtsp_endpoints (Andy's own), face ID on each
    camera_check.py --db --live camera-1  live face ID on one of them; URLs come from the table and are never printed

Pictures and report.json go to ~/.local/state/void-cameras/ (outside git, readable by you only). Run by Andy.
Author: Luther (Claude, Claude Code), 2026-12-01.
"""

import argparse
import getpass
import json
import os
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")          # its messages would show the address with the password
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")
import cv2  # noqa: E402

OUT = Path.home() / ".local/state/void-cameras"


def home_cameras(dsn: str) -> dict:
    """{name: url} from feeds.home_rtsp_endpoints; rows without a URL are left out."""
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("set default_transaction_read_only = on")
        return dict(conn.execute("select name, url from feeds.home_rtsp_endpoints where coalesce(url, '') <> '' order by name").fetchall())


def sub_stream(url: str):
    """The low-resolution stream of the same camera, when the URL says how: Thingino /ch0 -> /ch1, Amcrest subtype=0 -> 1."""
    import re
    for pattern, repl in ((r"/ch0(?=$|[?/])", "/ch1"), (r"subtype=0(?=$|&)", "subtype=1")):
        if re.search(pattern, url):
            return re.sub(pattern, repl, url, count=1)
    return None


def open_stream(url: str):
    return cv2.VideoCapture(url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000])


def first_frame(url: str):
    """(seconds, frame) or (seconds, None)."""
    t = time.monotonic()
    cap = open_stream(url)
    ok, frame = cap.read() if cap.isOpened() else (False, None)
    cap.release()
    return time.monotonic() - t, frame if ok else None


def watch(url: str, seconds: float) -> dict:
    """Reads for a while: frames per second, the longest gap, reads that failed, and the last frame."""
    cap = open_stream(url)
    r = {"opened": cap.isOpened(), "frames": 0, "failed_reads": 0, "longest_gap_s": 0.0}
    said, last, frame = cap.get(cv2.CAP_PROP_FPS) if r["opened"] else 0, None, None
    start = time.monotonic()
    while r["opened"] and time.monotonic() - start < seconds and r["failed_reads"] < 3:
        ok, f = cap.read()
        now = time.monotonic()
        if not ok:
            r["failed_reads"] += 1
            continue
        if last is not None:
            r["longest_gap_s"] = round(max(r["longest_gap_s"], now - last), 2)
        r["frames"] += 1
        last, frame = now, f
        if r["frames"] == 1:
            start = now                      # the frame rate is measured from the first frame
    cap.release()
    took = (last - start) if last else 0
    r["fps"] = round((r["frames"] - 1) / took, 1) if took > 0 else 0.0
    r["fps_announced"] = round(said, 1)
    if frame is not None:
        r["size"] = f"{frame.shape[1]}x{frame.shape[0]}"
    r["frame"] = frame
    return r


def faces(report: dict) -> None:
    sys.path.insert(0, "/python/custom_libs")
    from _face_utils_v2 import FaceIDService
    for det in (320, 1280):                  # 320 is what v6 uses on the webcam; a wide shot has smaller faces
        ids = FaceIDService(det_size=(det, det))
        for ch, c in report["cameras"].items():
            p = OUT / f"cam{ch}.jpg"
            if not p.exists():
                continue
            t = time.monotonic()
            img = cv2.imread(str(p))
            found = [(ids._match_face(f.embedding)[0], int(f.bbox[3] - f.bbox[1])) for f in ids.app.get(img)]
            c[f"faces_{det}"] = {"found": [{"name": n, "height_px": h} for n, h in found], "seconds": round(time.monotonic() - t, 2)}
            (OUT / f"cam{ch}_faces_{det}.jpg").write_bytes(ids.label_img_bytes(p.read_bytes()))


def live_faces(url: str, seconds: float, throttle: bool) -> dict:
    """Face ID on the newest frame, again and again, at v6's webcam setting (320) and a finer one (1280)."""
    sys.path.insert(0, "/python/custom_libs")
    import numpy as np
    from _face_utils_v2 import FaceIDService
    ids = {det: FaceIDService(det_size=(det, det)) for det in (320, 1280)}
    cap = open_stream(url)
    if not cap.isOpened():
        return {"opened": False}
    newest, stop, wait = {}, threading.Event(), 1 / (cap.get(cv2.CAP_PROP_FPS) or 15) if throttle else 0

    def read():                              # its own thread, so a slow detection never looks at old frames
        failed = 0
        while not stop.is_set() and failed < 3:
            ok, f = cap.read()
            failed = 0 if ok else failed + 1
            if ok:
                newest["n"], newest["frame"] = newest.get("n", 0) + 1, f
            time.sleep(wait)
        newest["ended"] = True
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    r = {"opened": True, "looked": 0, "seen": []}
    best, seen_n, start = {}, 0, time.monotonic()
    print(f"Looking for {seconds:.0f} s. Walk up, stop, look at the camera, then look away.", flush=True)
    while time.monotonic() - start < seconds and not newest.get("ended"):
        if newest.get("n", 0) == seen_n:
            time.sleep(0.02)
            continue
        seen_n, frame = newest["n"], newest["frame"]
        r["looked"] += 1
        for det, s in ids.items():
            for f in s.app.get(frame):
                e = f.embedding / np.linalg.norm(f.embedding)
                sims = [float(x) for x in np.dot(s.known_face_encodings, e)] if s.known_face_encodings else [0.0]
                hit = {"t": round(time.monotonic() - start, 1), "det": det, "name": s._match_face(f.embedding)[0],
                       "closest": s.known_face_names[int(np.argmax(sims))] if s.known_face_names else "", "similarity": round(max(sims), 2),
                       "height_px": int(f.bbox[3] - f.bbox[1]), "detector": round(float(f.det_score), 2)}
                r["seen"].append(hit)
                print(f"  {hit['t']:5.1f} s  [{det:4}]  {hit['name']:10} similarity {hit['similarity']:.2f} (0.45 is a match)  face {hit['height_px']} px", flush=True)
                if hit["similarity"] > best.get((det, hit["name"]), (-1,))[0]:
                    best[(det, hit["name"])] = (hit["similarity"], frame.copy())
    stop.set()
    reader.join(10)
    cap.release()
    for (det, name), (_, frame) in best.items():
        jpg = cv2.imencode(".jpg", frame)[1].tobytes()
        (OUT / f"face_{name}_{det}.jpg").write_bytes(ids[det].label_img_bytes(jpg))
    for det in ids:
        h = [x for x in r["seen"] if x["det"] == det]
        names = {n: sum(x["name"] == n for x in h) for n in sorted({x["name"] for x in h})}
        print(f"setting {det}: looked {r['looked']} times, {len(h)} faces: {names or 'none'}", flush=True)
    return r


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="nvr")
    ap.add_argument("--channels", default="0,1,2,3,4", help="recorders count from 1, or some from 0; the ones without a picture are skipped")
    ap.add_argument("--seconds", type=float, help="per stream (15), or of live face ID (60)")
    ap.add_argument("--template", default="", help="source with {ch} and {sub}; no login is asked")
    ap.add_argument("--path", default="/cam/realmonitor?channel={ch}&subtype={sub}",
                    help="RTSP path with {ch} and {sub}; Thingino cameras: '/ch{sub}' with --channels 1")
    ap.add_argument("--no-faces", action="store_true")
    ap.add_argument("--live", metavar="CHANNEL", help="only live face ID on this camera (a channel, or a name with --db)")
    ap.add_argument("--db", action="store_true", help="cameras from feeds.home_rtsp_endpoints; no login is asked")
    ap.add_argument("--dsn", default="host=zeus user=void dbname=void connect_timeout=5")
    a = ap.parse_args()
    a.seconds = a.seconds or (15 if a.live is None else 60)
    if a.db:
        cams = home_cameras(a.dsn)
        if not cams:
            print("feeds.home_rtsp_endpoints has no camera with a URL yet.")
            return 1
        if a.live is not None and a.live not in cams:
            print(f"No camera named {a.live!r}. Known: {', '.join(cams)}")
            return 1
        a.host, a.channels = "home", ",".join(cams)
        url = lambda ch, sub: cams[ch] if sub == 0 else sub_stream(cams[ch])                 # noqa: E731
    elif a.template:
        url = lambda ch, sub: a.template.format(ch=ch, sub=sub)                        # noqa: E731
    else:
        user = input(f"login for {a.host} [admin]: ").strip() or "admin"
        word = getpass.getpass("password (not shown): ")
        url = lambda ch, sub: (f"rtsp://{quote(user, safe='')}:{quote(word, safe='')}@{a.host}:554"          # noqa: E731
                               + a.path.format(ch=ch, sub=sub))
    global OUT
    if a.host != "nvr":                      # every other camera gets its own folder; the recorder's stays where it was
        OUT = OUT / a.host
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("cam*.jpg" if a.live is None else "face_*.jpg"):
        old.unlink()
    if a.live is not None:
        live = a.live if a.db else int(a.live)
        r = live_faces(url(live, 0), a.seconds, bool(a.template))
        (OUT / (f"live_{live}.json" if a.db else "live.json")).write_text(json.dumps(r, indent=1))
        print(f"Done. Pictures and live.json: {OUT}" if r["opened"] else "No picture: wrong login, or the stream is off. Stopped after one try.")
        return 0 if r["opened"] else 1
    channels = a.channels.split(",") if a.db else [int(x) for x in a.channels.split(",")]
    if not a.db:                             # the recorder: one login for all channels, so one try decides
        took, frame = first_frame(url(channels[min(1, len(channels) - 1)], 0))
        if frame is None:                    # one try only: a wrong password many times over can lock the account
            print(f"No picture after {took:.1f} s: wrong login, or the stream is off. Stopped after one try.")
            return 1
    report = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "host": a.host, "cameras": {}}
    for ch in channels:
        if first_frame(url(ch, 0))[1] is None:
            print(f"channel {ch}: no picture, skipped", flush=True)
            continue
        c = report["cameras"][ch] = {"connect_s": [], "connects_ok": 0}
        for _ in range(3):
            s, f = first_frame(url(ch, 0))
            c["connect_s"].append(round(s, 2))
            c["connects_ok"] += f is not None
        for sub, name in ((0, "main"), (1, "sub")):
            if url(ch, sub) is None:         # a table URL whose sub stream can't be worked out
                c[name] = {"fps": "-", "longest_gap_s": "-", "failed_reads": "-", "note": "not tested"}
                continue
            r = watch(url(ch, sub), a.seconds)
            f = r.pop("frame")
            c[name] = r
            if sub == 0 and f is not None:
                cv2.imwrite(str(OUT / f"cam{ch}.jpg"), f)
        print(f"camera {ch}: connects {c['connects_ok']}/3 {c['connect_s']} s | main {c['main'].get('size')} {c['main']['fps']} fps, "
              f"longest gap {c['main']['longest_gap_s']} s, failed {c['main']['failed_reads']} | sub {c['sub'].get('size')} {c['sub']['fps']} fps", flush=True)
    got: dict = {}
    ts = [threading.Thread(target=lambda ch=ch: got.__setitem__(ch, watch(url(ch, 0), a.seconds))) for ch in report["cameras"]]
    [t.start() for t in ts]
    [t.join() for t in ts]
    for ch, r in got.items():
        r.pop("frame")
        report["cameras"][ch]["together"] = r
    print("all at once: " + ", ".join(f"{ch}: {r['fps']} fps gap {r['longest_gap_s']} s" for ch, r in sorted(got.items())), flush=True)
    if not a.no_faces:
        try:
            faces(report)
        except Exception as e:
            report["faces_error"] = f"{type(e).__name__}: {e}"
            print("face ID failed:", report["faces_error"])
    (OUT / "report.json").write_text(json.dumps(report, indent=1))
    print(f"Done. Pictures and report: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
