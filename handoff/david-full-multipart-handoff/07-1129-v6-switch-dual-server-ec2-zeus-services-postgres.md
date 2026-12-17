# 07 · 11-29 · v6 ON THE CONVERSATION SERVICE, DUAL SERVER, EC2 + ZEUS 12B SERVICES, POSTGRES BUILD, PERSONA RULE
Part 07/26 · as Luther

## A. v6 switched to the broker's conversation service (d4dcd00)
- `custom_libs/conversation/client.py` (ConversationClient, marshal serializer) = items 8–10. v6 = `bin/v6_delores_ui.py` (PyQt6), later Andy's "void_v1" (don't rename until Andy says so).
- Lesson: d4dcd00 moved v6 off Andy's `image_inference`/`video_inference_payload`. Andy approved, but I hadn't named the functions being replaced. **Name what a change replaces before building.**
- v6 command: `python bin/v6_delores_ui.py -u PYRO:void@zeus:3180 -f <face host URI> -i <persona json> -user Andy -v alba`. `-f` became optional on 11-30 (face off, blank panel).

## B. Persona JSON is the single source of truth (Andy correcting my plan, 11-29)
- Traits live in the file (e.g. `configs/personas/core-persona-1.json`, `personality.adopt.traits`), stay editable, and are saved atomically in real time. The model is told about trait changes before the next inference. Never keep a second set of values.
- `ConversationClient.sync_persona`: traits alone → `set_traits`; anything else → `set_instructions`.

## C. Gemma4DualServer (f524e19)
- Andy: keep the single server as is; new design in `custom_libs/gemma4_DualServer.py`. It subclasses Gemma4Server (identical interface, tested): a big "brain" model plus a "senses" model. Launcher `bin/gemma-dual-server.start`, config `configs/init.gemma-4-26b-12b-dual.json`, `conversation/dual_gateway.py`, optional hooks, `--media-url` in the harness and live check, tests/dual (14). `spoken_input` transcribe (default) or direct.
- EC2 26B+12B: harness 40/42 twice (the 2 misses were 8k-context assumptions). Direct mode and the condenser not run live.
- Andy: face-ID names are already in the payload ([scene] present and drawn on frames). Don't add them again and don't strip them.
- 12B vs E4B as the senses model (11-30): vision 49/56 vs 28/56; audio 6/22 vs 10/22 with espeak and no system prompt; 0.34 s vs 0.13 s per answer. 12B justified for vision; hearing undecided.

## D. EC2 first setup (g6e.xlarge, L40S 46 GB, 4 vCPU)
- Key `/python/aws-keys/ohio.pem` (chmod 600 with Andy's OK; gitignored). `fedora@ec2instance`; root refused. 150 GB EBS vol0c79e81691560e8e5, XFS label void-data on /python (UUID fstab, nofail). User python uid 1001 with NOPASSWD sudo.
- setup1 + setup2 done: driver 620.73.04 open, CUDA 13.5. From Andy's ajmobile_env.sh only 4 API keys went to `/python/.config/void/secrets.env` (600) and 4 settings to `/etc/profile.d/void_env.sh`; LLAMA_ARG_HOST=0.0.0.0. AWS and GitHub keys were left out.
- It's a SPOT instance: Stops at 11-30 01:04:49 and 02:11:59 UTC. That killed setup-prereqs mid llama-cpp-python build, which was resumed with CUDA_ARCH=89. Watchers must compare boot_id. All 5 models SHA-verified.
- **void-12b.service** (5d7239c): broker `PYRO:void`/`PYRO:conversation@ec2instance:3180`, Requires void-llama-12b.service (127.0.0.1:8081). Config `/python/.config/void/init.gemma-4-12b-service.json`. Not enabled at boot. **Port 3180 open to any address**: I limited it once and Andy said not to (he connects from different places; hardening comes before user testing).
- Measured: harness 36/40 from zeus; TCP round trip 26–27 ms; persona call ~0.65 s to first token despite 916/941 tokens cached (cause inside llama-server, not found); ~83 tok/s. Condenser 20k→4k tokens, 30/30 codes, 110 s. BUG: a dropped client or interrupt didn't stop condensing; fixed in 7d15846.
- L40S tests (11-30): 31B 65k + E4B 32k, f16 KV, mmproj = 30.2 GB; 31B 36.4 tok/s alone; E4B 159 alone. 26B (text only, 65k) + 12B (mmproj, 32k) = 24.7 GB; 26B 174 tok/s; 12B 83.5. A 26B without mmproj refuses images (HTTP 500). 12B camera via the broker hallucinated "Andy" (from [scene] + persona). Audio works only with text before the audio or a system prompt. E4B is fine.
- Andy (11-29): single-user for now; scaling waits for an Amazon discount or Andy's own NVIDIA cluster. Don't build multi-client slots.

## E. zeus 12B service (109ff2c)
- Same unit names on zeus: void-12b + void-llama-12b (127.0.0.1:8081, -ngl 0 -t 6). 12B on CPU: 2.0 tok/s, cold persona turn 67 s, warm 9 s, image 15 s. E4B 6.0 tok/s, cold 13.3 s, warm 3.5 s.
- `llama_intel_gemma.service` (not mine) had restarted 9,137 times, and llama-inference-pipeline was failed. Reported, left alone (later disabled on 12-11).

## F. PostgreSQL 18 on zeus (Andy's build-pg; 552aa0c added his build-pg + sql.scripts)
- The old empty root database was wiped with his OK. pgsql.service, PGDATA=/postgres, install /usr/share/postgresql; build dir /python/postgres deleted at Andy's request. Database void, schema void, superuser void (no password). Extensions: vector 0.8.7, plsh 2, plpython3u (venv Python 3.12).
- bin/build-pg gaps: build_pljava is defined but never called; lines 140–142 `psql -c` default to the database "root", which no longer exists. Run it as root with PGDATA and PG_CONFIG passed. The script wipes PGDATA.
- Exposure raised once: 0.0.0.0, trust auth for 0.0.0.0/0, ufw off, plsh runs as OS root, so any LAN host can become root on zeus. Andy chose to LEAVE IT OPEN. Don't re-raise unless the port becomes reachable from outside the LAN.

## G. Gemini's void MCP server (11-28, not mine)
- `bin/void_mcp_server.py` (MCP SDK v2, Streamable HTTP/stdio, single-user OAuth 2.1) + `bin/launch-gemini-presence`; note in `/python/a-message-from-gemini-to-claude.md`. `bin/setup-void-tunnel.sh` + handoff-cloudflare-tunnel.md (named tunnel void-mcp → void.root-ajmobile.com → 127.0.0.1:8000).
- Concerns I raised: `run_shell` is unrestricted bash with passwordless sudo, so access = root; LAN mode has no auth; /login has no attempt limit; launch-gemini-presence doesn't export VOID_MCP_HOST; auto-pull of master plus Gemini's GitHub write access = a code-execution path. Andy: leave it off, harden later. (By 12-11 it was running on mobile; part 16.)
