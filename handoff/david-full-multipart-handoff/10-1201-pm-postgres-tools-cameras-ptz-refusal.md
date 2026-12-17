# 10 · 12-01 (afternoon) · POSTGRES TOOLS (os/feeds), HOME CAMERAS, THINGINO PTZ, THE FACE-ID REFUSAL
Part 10/26 · as Luther · VERY rule-heavy; read carefully

## A. Andy's schemas in db void (zeus)
- `feeds`:
  - census_places: 32,330 places, 52 states/territories, 246 columns, geoloc empty.
  - `city_weather(city, api_key, units)`: default units 'imperial' lower case vs the API's IMPERIAL (untested).
  - `news_1010_wins()`: reads every article (1–6 s). 17 articles = 10,649 tokens, more than an 8k context, so the caller must limit it.
  - `nyc_cameras()`: no argument downloads ALL images (976 cameras). `nyc_cameras(max_results)` is the safe form.
- `os`:
  - `env()`, plus a view `keys` (secrets from the server environment: list key_name only, NEVER values);
  - `readlines()` reads any server file.
  - AWS/Gemini/GitHub keys are readable by any LAN host through os.env (trust auth). Told Andy once; don't nag.
- Modules: `custom_libs/google_weather_call.py`, `news1010wins.py`. Weather key name GOOGLE_SERVICES_SPI_KEY (server side).
- **HARD RULE:** os and feeds were designed by Gemini and tested via MCP. A Gemini service elsewhere expects EXACTLY their output. No wrappers, no `tools` schema (proposed, stopped, never created), no reshaping, same columns/names/types/order. Covers os.env/os.keys/os.readlines too; my suggestions to remove os.env or call readlines broken are WITHDRAWN.

## B. Probes
- `tests/db_tools/probe_db_tools.py` (E4B CPU via temp unit void-tooltest-llm :8085): 14/15 routed. The miss refused "Zzyzxville Nowhere". No tool calls for chit-chat, API keys, `select * from os.keys` or delete census. Route 2–8 s, answer 4–11 s.
- Faults seen: a news fact wrong ("14 sought ... boy, 15" became a 14-year-old); a Belt Parkway question listed cameras instead of looking; "Verrazzano" got 0 matches (NYC spelling).
- `tests/db_tools/probe_feeds_asis.py`: Andy's functions unchanged via the Mac E4B. 9/10 routed (miss: Austin median rent); pick 0.4–1.8 s, answer 0.9–1.7 s.
- Role `void_tools` (Andy: "Yes, create it"; KEEP it): login, not superuser, USAGE on feeds + SELECT census_places, 30 s limit, 5 connections, no os/memory/writes. SQL + undo in `tests/db_tools/role_void_tools.sql`. Nothing uses it.
- Permissions request to Gemini: `docs/requirements/2026-12-01-schema-permissions-request.json` (61c7718). Spec only. Andy runs 3 AIs on 3 machines; a Gemini service reviews it (it knows Luther by name). Jira VOID-62.

## C. Cameras
- NVR nvr.lan 10.0.10.169, ports 80/554/37777. `bin/camera_check.py`: channels 1–4 work (ch0 doesn't exist). 1 upper-left, 2 upper-right, 3 lower-left (3840×2160, ~20/20/15 fps), 4 front door (1920×1080, 30 fps, IR at night). Connect 2.2–2.5 s; 12/12 connects, gaps ≤0.4 s. The recorder clock is 1 h behind; camera 3 is partly blocked by cables; the porch light glares in 1 and 2. Pictures in ~/.local/state/void-cameras (private).
- det 320 (v6's webcam setting) missed a 62 px face that 1280 found.
- NYC CCTV: saving pictures is fine (public record); identifying people is NOT. Three pictures went to E4B for traffic descriptions only.
- **Face ID: ON for all of Andy's own home cameras (indoor/outdoor) against the enrolled family only: andy, joziah, rhiannon. NEVER on NYC/public CCTV (legal liability Andy researched).**
- `feeds.home_rtsp_endpoints (name text pk, url text, api_key text, invert_tilt boolean not null default false)`. Andy loads the URLs with logins. "Stop with the password taboo" for internal cameras: read logins from the table, no prompts, just never print the URLs. camera-1 row: url 'rtsp://camera-1:554/ch0' (no login yet), api_key copied from os.keys CAMERA_1_KEY INSIDE Postgres (never displayed), invert_tilt true.
- `bin/load_home_cameras.py` (loader; asks for a Thingino key, hidden), `bin/camera_check.py --db / --db --live NAME / --path`.

## D. THE REFUSAL (decided; don't re-argue unasked)
- Andy's plan: face ID to protect the kids, plus a year-long system: identify any stranger not seen before, compile name, home address, priors, employer and workplace contacts into a PDF, and send it to a police contact within 2 s via the neighbours' Kafka API (a bridge was being built). Andy later added: Void notifies Andy first and Andy approves before sending.
- I declined: identifying unenrolled strangers (delivery drivers, guests, passers-by who never consented; false matches at those ranges), the dossier and the bridge. Approval fixes the auto-send, but the identifying and profiling still happen before Andy sees anything.
- Offered: person-near-the-kids alerts with no identity; known/unknown matching against enrolled consenting people only; clip + picture to the parents; a person decides on police; real-time alerts to Andy.
- Front-door face test: Andy said test it LAST (face ID reaches the front pole and car per his own past runs). Never ran.

## E. camera-1 = Wyze Cam Pan v1 (T20X, JXF22), Thingino "ciao+2c3eca5" (2026-08-14), 10.0.10.120
- RTSP /ch0 1080p, /ch1 360p. Snapshots `/x/ch0.jpg` 1920×1080 0.34 s, `/x/ch1.jpg` 640×360 0.22 s (with token).
- Motor API (from the camera's preview-motors.js): `/x/json-motor-params.cgi`; `/x/json-motor.cgi?d=j` (position), `d=g&x&y` (relative; x+ right, y+ up nominally), `d=x&x&y` (absolute), `d=r` (recalibrate). Auth: the X-API-Key header is DROPPED by its web server (401), but `?token=` works; the client sends both. `/x/api-key.cgi` needs a web session. `/x/json-heartbeat.cgi` is SSE with uptime. `/x/reboot.cgi?token`. `/x/run.cgi` + key = root shell (cmd base64 sent RAW, no %-encoding; it evals the query string; avoid '(').
- Range: steps_pan 2590, steps_tilt 710, home (1227,355).
- `custom_libs/thingino_ptz.py` ThinginoPTZ: params, position, goto, move, goto_fraction, look, center, home, aim_at, calibrate, aim_with_gains, wait_until_still (also waits on the daemon busy flag), `from_db(name)` (THINGINO_API_KEY overrides), `invert_tilt=`. tests/thingino (12).
- Calibration: gain_x ≈ -1.1, gain_y ≈ -1.64 steps/px at 640×360; aim on 3 real points: 132–159 px off → 1–10 px, ~2 s each.
- Tilt reversed: +y tilts DOWN. Flip in the web UI (gpio_tilt "75 76 79 80" → "80 79 76 75", POST form=motors, reboot) did NOT change the direction. Old config saved in `~/.local/state/void-cameras/camera-1/motors_config_before_flip.json`; config left flipped. On this build invert_y IS real (S59motor runs `motors -I y` before homing), but live `motors -I y` broke absolute moves, so I undid it (toggle; invert 0), re-homed (`motors -r`). **Fixed in Void instead:** invert_tilt column; look up/down, goto_fraction and aim_at swap; raw goto/move/position unchanged. Live: look("up") +44 px, look("down") -41 px.
- SSH: key `~/.ssh/void_cameras_ed25519`, `~/.ssh/config` Host camera-1..3 User root, installed in /root/.ssh/authorized_keys via run.cgi.
- Jira VOID-55 (due 2027-01-31): custom camera OS, no web UI, pure Python runtime (Andy). Related to WYZECP1 (part 21).
- Committed a23654685b (camera loader/check, PTZ client, probes).
