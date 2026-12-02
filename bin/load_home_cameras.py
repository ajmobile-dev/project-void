#!/python/.venv/bin/python
"""
Fills feeds.home_rtsp_endpoints with Andy's own cameras. Andy types each login once; the URLs go straight into
the table (insert or replace by name) and are never printed. Add more cameras to CAMERAS, or insert rows by hand.

    load_home_cameras.py && camera_check.py --db

Author: Luther (Claude, Claude Code), 2026-12-01.
"""
import getpass
import sys
from urllib.parse import quote

import psycopg

DSN = "host=zeus user=void dbname=void connect_timeout=5"
# (login group, default user, [(name, host, path)])
CAMERAS = [
    ("the recorder (nvr), all four outdoor cameras", "admin", [
        ("outdoor-upper-left", "nvr", "/cam/realmonitor?channel=1&subtype=0"),
        ("outdoor-upper-right", "nvr", "/cam/realmonitor?channel=2&subtype=0"),
        ("outdoor-lower-left", "nvr", "/cam/realmonitor?channel=3&subtype=0"),
        ("outdoor-front-door", "nvr", "/cam/realmonitor?channel=4&subtype=0"),
    ]),
    ("camera-1 (Thingino, indoor)", "thingino", [
        ("camera-1", "camera-1", "/ch0"),
    ]),
]


def main() -> int:
    rows = []
    for group, default_user, cams in CAMERAS:
        user = input(f"login for {group} [{default_user}]: ").strip() or default_user
        word = getpass.getpass("password (not shown): ")
        login = f"{quote(user, safe='')}:{quote(word, safe='')}@"
        for name, host, path in cams:
            key = None
            if path.startswith("/ch"):           # Thingino: pan/tilt and settings need the web API key
                key = getpass.getpass(f"API key for {name} (made in its web interface; Enter to skip): ").strip() or None
            rows.append((name, f"rtsp://{login}{host}:554{path}", key))
    with psycopg.connect(DSN) as conn:
        conn.executemany("insert into feeds.home_rtsp_endpoints (name, url, api_key) values (%s, %s, %s) "
                         "on conflict (name) do update set url = excluded.url, "
                         "api_key = coalesce(excluded.api_key, feeds.home_rtsp_endpoints.api_key)", rows)
        have = conn.execute("select name, api_key is not null from feeds.home_rtsp_endpoints order by name").fetchall()
    print(f"Saved {len(rows)} cameras. In the table now: "
          + ", ".join(f"{n}{' (API key)' if k else ''}" for n, k in have))
    return 0


if __name__ == "__main__":
    sys.exit(main())
