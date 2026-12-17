# 03 · HOSTS, SERVICES, PORTS, RESTART COMMANDS
Part 03/26 · current as of 2026-12-17 08:30 EST unless dated

## mobile (THIS host; ThinkPad P70)
- Fedora 44, KDE Wayland, i7-6700HQ (8 threads), 46 GB RAM, Quadro M600M 2 GB (Maxwell; desktop holds ~0.9–1.5 GB of it), /python ~405 GB free. User `python` uid 1000 (wheel). Sudo asks for a password → Andy runs it.
- `/python/.venv` = CPU stack (torch CPU; Quadro too small). PYTHONPATH=/python/custom_libs (from /etc/profile.d/ajmobile_env.sh, which holds live creds in plain text: grep single names only, never print ranges).
- installer quirks on this Fedora: ffmpeg-free conflicts with RPM Fusion ffmpeg (SKIP_SYSTEM=1); blas-devel cblas.h shadows OpenBLAS (`-DBLAS_INCLUDE_DIRS=/usr/include/openblas`).
- audio: default source = **BRIO 300 webcam mic** (`alsa_input.usb-046d_BRIO_300_...mono-fallback`). On 12-17 it was muted at 8% (that was why "speech recognition" failed); Andy unmuted it (45%). Laptop analog mic 73%. Jabra SPEAK 410 used earlier for barge-in (0.08 s buffers jam it; use 0.2 s). Recover a jammed sink: `pactl suspend-sink <n> 1/0`.
- webcams: video0 Intel MIPI, integrated video1/2, BRIO /dev/video3.
- running services: `mx-chat-link.service` (user unit: ssh tunnel 127.0.0.1:18766 → zeus 8766, the MQ hub), `void_mcp_server.service` (Gemini's void MCP + cloudflared tunnel void.root-ajmobile.com; Restart=on-failure, RestartSec 60, StartLimitIntervalSec 0).
- **still running from 12-17 (mine, background):** llama-server E4B on 127.0.0.1:8090, `-np 3` (`/ajmobile/android-studio/plugins/gemini/resources/llamacpp/llama-server -m .../gemma-4-E4B_q4_0-it.gguf --host 127.0.0.1 --port 8090 -c 32768 -t 4 -ngl 0 --jinja --alias gemma-4-E4B_q4_0-it.gguf -dev none --no-mmproj -tb 8 -np 3 --cache-reuse 256`). Stop it by PID when no longer needed.
- llama-server binaries: the Android Studio bundled build (9660; it has a Vulkan backend that crashes on the Quadro → `-dev none`, strip VK_* from env); llama-server is NOT in /usr/local/bin here.
- speed (i7-6700HQ CPU): E4B ~6.8 tok/s at `-t 4` (`-t 8` gives 2.2); prompt reading 5–10 tok/s; 26B-A4B Q4_K_M ~6.8 tok/s at `-t 4`.
- CDP ports: v8 page 9229 (only if `V8_CDP_PORT`), desks 9224–9226 when debugging, raw Qt :9222 (adds `--remote-allow-origins=*`; must never leave loopback).
- hostname history: called "mobile" (mobile.lan 10.0.10.193).

## zeus (Ubuntu 26.04 LTS; i5-8600K 6c; 38 GB; AMD RX 560 2 GB, no NVIDIA; LAN 10.0.10.2)
- user `python` (HOME=/python), passwordless sudo, `ssh zeus 'sudo -n …'` from mobile works. /python on its own NVMe. core_models/ 132 GB. Sparse checkout excludes `/db_data_loads/` (zeus-owned).
- **PostgreSQL 18** (pgsql.service, enabled; PGDATA=/postgres): db `void`, superuser `void` with no password, pg_hba trust 0.0.0.0/0, listening 0.0.0.0. Andy chose to LEAVE IT OPEN. Extensions: vector 0.8.7, plsh, plpython3u. Schemas: memory (schema v4), feeds, os, void, chat. Also db `mx_chat` (hub), `mx_chat_next` (staging), `mx_test` (throwaway, owner void). work_mem=16GB.
- **void-broker.service** (enabled, permanent since 12-10): Pyro5 :3180, `bin/gemma-server.start -c /python/.config/void/init.gemma-4-26b-a4b-zeus.json` (the name says 26B; it uses whatever llama_cpp-server serves). Objects `PYRO:void@zeus:3180` and `PYRO:conversation@zeus:3180`. 12-12 note: its `llama_server_url` was pointed at the MacBook E4B (`http://r-mbp.lan:8080`); later re-pointed at :8083. Check the config before assuming.
- **llama_cpp-server.service** (enabled at boot, 12-11): E4B q4_0 QAT + mmproj (vision/video/audio), `--port 8083 -c 18192 -np 1 -ngl 0 -fa on -ctk f16 -ctv f16 -t 6 --jinja --alias gemma-4-e4b`. **12-17: now `--host 0.0.0.0`** (was 127.0.0.1), so it's reachable at `http://zeus:8083`. Unit `/usr/lib/systemd/system/llama_cpp-server.service`; backup `.bak-20261217`.
- **mx-chat.service**: the Java RabbitMQ MCP hub on :8766 (public `https://chat.root-ajmobile.com/mcp/<name>`). Jar `/opt/mx-chat/hub.jar` (bounce build 5e5870af). Rollbacks: `hub.jar.before-selfreg`, `hub.jar.before-bounce`, `mx-chat.service.before-selfreg`, `~/mx-chat-next/mx_chat.before-selfreg.dump`. Staging :8767 (`~/mx-chat-next/run.sh` = old jar, `run-bounce.sh` = bounce jar). RabbitMQ on loopback :5672.
- Jira on :8080 (Java). Not a model.
- transient (gone after a reboot): `void-embed-text` :8090 (embeddinggemma-300m), `void-embed-vision` :8091 (siglip2). Not running since a zeus reboot, so memory recall falls back to words only.
- disabled: `llama_intel_gemma` (missing script), `void-12b`/`void-llama-12b` (never start void-12b: it takes 3180).
- cameras: NVR nvr.lan 10.0.10.169 (ch1–4; old password kept until Andy changes it, never in code); camera-1 = Wyze Cam Pan v1 on Thingino, 10.0.10.120.

### zeus restart recipes (as python, `sudo -n systemd-run --quiet --unit=NAME --uid=python --gid=python -p NoNewPrivileges=yes -E HOME=/python …`)
- embed-text (`-p Restart=on-failure`): `/usr/local/bin/llama-server -m /python/core_models/gguf/embeddinggemma-300m-qat-q8_0-gguf/embeddinggemma-300m-qat-Q8_0.gguf --embeddings --pooling mean -c 2048 -b 2048 -ub 2048 -np 1 -ngl 0 -t 4 --host 127.0.0.1 --port 8090 --alias embeddinggemma-300m`
- embed-vision (`-p Restart=on-failure -E PYTHONDONTWRITEBYTECODE=1 -E HF_HUB_OFFLINE=1`): `/python/.venv/bin/python /python/.local/state/void-embed/void-vision-embed-server --threads 4`
- tunnel to Mac (`-p Restart=always -p RestartSec=5`): `/usr/bin/ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -L 127.0.0.1:8080:127.0.0.1:8080 python@r-mbp`
- tunnel to the g7e: run as ROOT (drop --uid/--gid): same ssh plus `-o StrictHostKeyChecking=accept-new -i /aws/keys/ohio.pem fedora@ec2instance`
- DB backup before migrations: `pg_dump -h localhost -U void -d void -Fc -f /python/.local/state/void-backups/<name>.dump`

## macbook (new hostname "macbook" 12-17; was r-mbp; 10.0.10.215)
- MacBook Pro 2021 M1 Pro 16 GB, macOS 27.2.1, bash 3.2. `/python` → /Users/python (synthetic.conf). Andy's wife uses it too.
- llama-server **:8080** E4B (LaunchDaemon `com.local.void-gemma`, HOST=0.0.0.0, -c 8192, log ~/Library/Logs/void/gemma.log). Answers from the LAN: `http://macbook:8080`.
- measured: E4B GPU 34 t/s gen (f16 KV 45), 12B 18 t/s, 26B does NOT fit; E2B 75 t/s.
- ssh: from zeus `ssh python@r-mbp`. Mobile's key isn't on it. ssh can't bootstrap launchd, so Andy runs those with sudo.

## EC2 (us-east-2, spot, Andy's AMI; host alias `ec2instance`)
- 11-29/30: g6e.xlarge L40S 46 GB (instance `void` i-036996882e709a841). 12-01+: **g7e** RTX PRO 6000 Blackwell 96 GB, 32 vCPU, 249 GB RAM, 150 GB xfs /python (UUID fstab, nofail), 1.7 TB ephemeral nvme unformatted. Login `ssh -i /aws/keys/ohio.pem fedora@ec2instance` (root refused). Never act on `do_not_touch` i-089dbe45f74a2209a.
- 12-17 (Andy said): **`ec2instance:3180` = llama-server Gemma 4 12B QAT q4_0 (64k ctx, 1 slot); `ec2instance:3181` = llama-server 26B-A4B q4_0 (84k, 1 slot).** Both verified as llama-servers via /props.
- older recipe on the EC2 (12-01): transient `void-llama-g7e` = `llama-server -m $D/gemma-4-12b-it-qat-q4_0.gguf --mmproj $D/mmproj-gemma-4-12b-it-qat-q4_0.gguf --host 127.0.0.1 --port 8080 -c 262144 -np 2 -b 4096 -ub 2048 -ngl 99 -fa on -t 8 --jinja --alias gemma-4-12b` (D=/python/core_models/gguf/gemma-4-12b-it-qat-q4_0-gguf). The 26B version uses gemma-4-26B_q4_0-it.gguf plus gemma-4-26B-it-mmproj.gguf.

## asus
- headless box with an OS preconfigured for the dashboard = the deployment target. ThinkPad numbers are worst case. Ask Andy for its hostname/GPU before testing there.

## model files
- E2B, E4B, 12B, 26B-A4B, 31B GGUFs in `/python/core_models/gguf/` on each host (SHA-verified on the EC2).
- desk configs: `configs/init.void-desk.json` (E4B local 8090, warmup false, thinking on), `init.void-desk-e2b.json`, `init.void-desk-rmbp.json` (remote Mac), `init.void-desk-26b.json` (untracked).
