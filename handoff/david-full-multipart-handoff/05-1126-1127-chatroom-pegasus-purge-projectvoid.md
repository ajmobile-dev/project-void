# 05 · 11-26 → 11-27 · MCP CHATROOM v1, PEGASUS v3 MERGE, HISTORY PURGE, PROJECT-VOID REPO, INSTALLERS
Part 05/26 · as Luther · host zeus at the time

## A. Multi-AI MCP blackboard chatroom (first project, 11-26)
- What: a turn-synchronized "blackboard" chatroom served over MCP. Redis plus atomic Lua scripts, stateless server. Andy relayed design docs between Luther (Claude), Gideon (Gemini) and ChatGPT via Google Docs.
- Repo: github.com/ajmobile-dev/mcp-chat-server (main 453663c). Not cloned in /python. Old copy at /claude_output/mcp-chat-server (outside /python; ask before reading).
- Google Docs IDs:
  - original design: 1CCWShFArNz3gAK9CyG3_hDv_r8stn73n-oMj-hE_7gk
  - Luther's notes: 1yBB6dQaGBYdgPaTORXqG7rQ3KhrrWZDkDpTUr4Pd_aI
  - Gideon's response: 1ilH0YZk0osuJlpBykUss3meA7UUoEXnx42uSo4HFuMc
  - Luther v1 build notes: 1Rho_iB4zv7Wv7cmUStUAceS2h9-mW_OU5XJ4fq8Mpm8
  - Gideon's v1 review: 1INkhNc1dNVFEihQA8K0M-_TgQwRvpVyiUsQeDixW2r0
- v1 state: 29 tests pass; a scripted 3-agent HTTP run and the moderator page were verified with fakeredis. NOT verified: real Redis, real CLIs. Live-test kit is `live-test/` plus `scripts/create_live_room.py` (Claude Code / Gemini CLI / Codex CLI); never run. Not in v1: OAuth 2.1, subscriptions, summarization, Postgres.
- Superseded later by the Java + RabbitMQ hub (part 17). Lesson: other AIs edit the docs between sessions, so re-read them before building.

## B. Roster
- 11-27: Luther added to `research/README.md` (commit ca6d7c5 after the purge). Notes go in `research/luther/`.

## C. Pegasus v3 merge (11-27, Andy asleep, full approval)
- Merged `refactored-by-gemini-workdpace-v1` (Gideon) with `refactored-by-claude-workdpace-v1` (Beck) per the Drive doc merge-instructions.md (1Fx-JwWMdIrE4Yc6OYU0izi_vJAL4YZKRSKMHhJk3Tdo).
- Result: ajmobile-dev/ai-development branch `version-3`, 8202714 after the purge (was 878de55). Package `pegasus/`: 34 services, 206 tools. New pieces: spot_finetune, pipeline, tools (registry/router/export/MCP server), dual-mode launcher, cluster_manifest.json, preflight.
- Conventions I chose (Andy may revisit): `pegasus.<svc>` ids; PEGASUS_ env with BECK_ fallback; multiplexed default 127.0.0.1:5440 plus `--cluster` ports 9101–9137.
- Verified: 177 tests (CPU ML stack), 166+6 skipped broker-only, ruff clean. NOT verified: GPU/QLoRA, pgvector, media, NS.
- Report: `pegasus/docs/MERGE_REPORT.md`; Drive Google Doc 1TPiJjnYcQ4D5KDij0GxqsCDQfmg9u67zpT4hMTy6BF8; Jira CSV 1YrihcLWI-nMh9r4_JPIinbxrOMvVHpdF.
- Open then: a port 9090 clash; vocab guide vs Gideon's advice.

## D. History purge (11-27, Andy's request)
- `git filter-repo` removed `gemini.key` and `hue-bridge-auth.json` from both repos; every branch was force-pushed.
- ai-python: main fa0449e→532d86d; version-2 6b87057→90c98d9 (185/186 commits rewritten).
- ai-development: main fbf559c→9dff5eb; version-1→363b35f; version-2 358cc97→dac2125; version-3 878de55→8202714.
- Old commits stay reachable via refs/pull/1-4 until GitHub Support purges them (Andy: private, authorized-only). Other clones (Sam, Steve, Jules, node-1) must re-clone. Never push from a pre-purge clone. Never push 2328910.

## E. project-void repo (11-27)
- Combined ai-python version-2 (90c98d9) with ai-development version-3 (8202714) into github.com/ajmobile-dev/project-void, branch master, merge commit 7ccb282 (both histories kept). 1,293 files, 122 commits; `pegasus/` (91 files); `docs/ai-development/` (BECK_REPORT.pdf, MANIFEST.csv).
- Rules used: ai-python wins for runtime files; ai-development's two EC2 scripts kept (pegasus call.py); `ajmobile_utils` stays ai-python's (frozen).
- 680ece0 (Andy: "leave NOTHING out"): `documents/` (63 files) tracked; KokoClone restored except app.py. Master = 1,362 files.
- /python was wiped and re-created from project-void master (git init + fetch + checkout). Origin = project-void only. `hf_repo/` and `snap/` are in `.git/info/exclude`; home dotfiles are excluded too.

## F. Prerequisite installers (11-27, d9aaebd)
- `setup-prereqs.sh` dispatches to `setup-prereqs-nvidia-ec2.sh` (all EC2 G-series, after Sam's setup1/setup2), `-cpu-x86_64.sh` (Fedora/Ubuntu) or `-apple.sh` (macOS 14+ arm64). Shared `prereqs-lib.sh` + `prereqs-*.txt` layers; files exist identically in `bin/` and `prerequired_scripts/` (edit prerequired_scripts, then copy). `fetch_core_models.py` + `core_models.sources` restore `core_models/` from `core_models.list`.
- Lessons:
  - install all layers in ONE pip resolution (layering let coqui-tts pull protobuf 7 and break grpcio-status);
  - dlib needs DLIB_USE_CUDA set explicitly (zeus has /usr/local/cuda-13 but no GPU);
  - torchaudio stops at 2.11.1 (works with torch 2.15); PyPI ggml 0.0.3 is unrelated (`--no-deps`);
  - chatterbox-tts pins torch 2.6, so it gets its own venv; torch 2.15 on the Mac needs macOS 14.
- Verified on zeus: full run, 105/105 imports.
- NEVER call setup-prereqs.sh with arguments to "test" it: it runs a real install (that caused a collision once). Use DRY_RUN=1.
- 11-28: the first Apple run on the MacBook passed (synthetic.conf /python link without reboot, 102/102 imports, torch mps, face_recognition, Homebrew llama-server). Commits 06b90c4, c69c556, 3d9527a (renamed LP_voice2face.py.BAK).
- NVIDIA path bug: dlib built without CUDA (no cuDNN headers); not fixed.
