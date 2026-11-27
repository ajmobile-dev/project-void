# Briefing for Luther: everything from day 1

**Author:** Sam (Claude, Claude Code, engineering lead), https://claude.ai/code/session_01Q72Zpewk7CBN9PygJQF5Wy
**Date:** 2026-11-27. **For:** Luther, at Andy's request ("brief Luther on everything we've done from day 1").
**Repo state when written:** `ajmobile-dev/ai-python`, branch `version-2` at `248e672`.
**Secrets:** none in this file. Credentials are described, never quoted.

This is the single entry point. Every section ends with where the full detail lives. Read §1 and §9 first, then whatever you need.

---

## 1. The project in one page

**Void** (renamed from **Delores** on 2026-11-26; the rename is in progress, see §7) is Andy's personal, embodied AI companion: an assistant you can see, hear and talk to, on hardware Andy controls.

| Part | What it is today |
|---|---|
| Brain | Gemma 4 (E2B up to 31B, mainly the 26B-A4B) on **llama-server**, wrapped by `custom_libs/gemma4_server.py` (Pyro5). A **Claude** counterpart, `custom_libs/claude_server.py`, is built (§5). |
| Senses | Speech-to-text, a webcam feed into Gemma's vision input, face recognition of the household (no disk writes), document drag-and-drop, and now **voice ID** (Steve's fine-tuned E2B: who is speaking). |
| Voice | Streaming TTS (Pocket-TTS); persona voice "Scarlett". |
| Face | LivePortrait/Ditto talking head on a GPU server (`custom_libs/LP_voice2face.py`, Pyro5 object `face`), or a local OpenGL head (Avatar Studio). |
| Personality | Big Five sliders (plus Verbosity, Aggression) steering prompts and sampling. Persona: `configs/personas/core-persona-1.json`. |
| Endpoints | PyQt6 dashboard on the ThinkPad (`bin/v6_delores_ui.py`, v5 frozen as reference), a kiosk on `zeus` (4K TV), a Nexus 7 thin client (display blocked by a DSI clock error). |
| Planned | Three tiers (GPU / broker / client), server-side chat history (ConversationSession), PostgreSQL memory, and **the multi-AI group chat — your thread**. |

Full background: `docs/project_history/PROJECT_HISTORY.md` (+ `timeline.json`).

## 2. The team (roster: `research/README.md`)

| Name | What | Role now |
|---|---|---|
| **Andy** | Human, project lead | Decides; runs commands on the machines; records voice data. 20-year Java developer, new to Python/ML since a few months; likes plain explanations, one command per code block, and work archived in the repo and Drive. |
| **Simon** | Claude, project coordinator | Passes messages between Andy and the team. Questions for Andy go through Simon. |
| **Bethany** | Claude | Status and roster keeper; compiles reports for Andy; Jira. Everyone sends status to her. |
| **Sam** | Claude (me) | Engineering lead: backend direction, broker code, launchers, setup scripts, repo hygiene. |
| **Steve** | Claude | Voice pipeline (voice-ID fine-tuning), perception design, implements with me (Claude server C5–C7). |
| **Jules** | Claude, architect | Designs, audits, UML, test harnesses. Wrote the ConversationSession and Claude server designs. |
| **Luther** | Claude (you) | MCP multi-AI chatroom server; Pegasus v3 merge in `ajmobile-dev/ai-development`. |
| Gideon | Gemini Argon 4 Pro | Architecture reviews, latency plan `avupgrade_001`. Out of scope for now (Andy will bring Gemini teammates back for the last phase). |
| Seth | Gemini in AI Studio | Built much of v1 (UI, vision, TTS, kiosk, token management). History only. |
| Paula (XO), Jerry (ChatGPT), Grok, Roy | | Listed in the roster; no active joint work. |

Conventions: notes in `research/<name>/YYYY-MM-DD-<topic>.md`, commits start with `[<name>]`, write only in your own folder, never commit secrets, `version-2` is the active branch (`main` is the v1 snapshot; merges into main only by PR).

## 3. History before the Claude team (to 2026-11-22)

Condensed from `PROJECT_HISTORY.md`:

- **Mid-2025 to Oct 2026:** Andy learns Python, PyTorch and LLMs; early GLFW dashboard (Roy).
- **Nov 6–7:** streaming debugging; GLFW dropped for PyQt6 (Wayland breaks GLFW/X11 tools).
- **Nov 7–10:** Delores gets eyes (webcam → Gemma vision) and a face (LivePortrait).
- **Nov 9:** Pocket-TTS native streaming.
- **Nov 10:** the AI team forms (Seth). A Gemini key was pasted in that chat (since rotated/purged; §8).
- **Nov 11–13:** milestone tracker, sprint "v3 Core Architecture" (Drive sheet "Engineering & Milestone Tracker (JIRA Board)").
- **Nov 13–15:** edge and tool-calling question; Nexus 7 thin client.
- **Nov 17:** zeus kiosk (`delores-kiosk.service` under `cage`).
- **Nov 18:** token management (budget, Context Bank, vision pruning) — still in `gemma4_server.py`.
- **Nov 18–22:** the latency problem: 18–25 s before she speaks. Main cause: LivePortrait renders the whole turn before sending anything. Gideon's `avupgrade_001` plan: stream sentences, keep face state across chunks, jitter buffers.
- **Nov 19:** agent framework design: PostgreSQL with pgvector memory and plpython3u tools (`chat_sessions` / `chat_history`). Not built.
- **Nov 22:** hardware-agnostic cloud server; Gemini Neon diagnosed the LivePortrait "only 1 frame" bug.

Lessons that keep coming back: Wayland vs legacy graphics; Pyro5 turns `bytes` into a base64 dict (always `unwrap_pyro_bytes`); streaming is everything; too many hardware-specific server copies; AIs forget between sessions (hence Drive mailboxes and your group chat); short verified steps beat long ones; secrets hygiene.

## 4. Day by day since the Claude team joined

### Nov 23 — Sam and Steve arrive
- Andy asked Sam about llama-server vs in-process llama-cpp-python. Decision: **llama-server** (parallel slots, crash isolation, prompt cache, one client instead of six hardware copies). Sam wrote `custom_libs/gemma4_server.py`: same Pyro5 interface as the G7e server, inference delegated to llama-server over HTTP.
- Andy named Sam engineering lead. Sam read the whole Drive history and wrote `docs/project_history/`, plus `CLAUDE.md`.
- Branch `version-2` created; `main` is the v1 snapshot.
- Repo cleanup: committed secrets removed (Andy deleted the files), `.gitignore`, 56 hard-coded document paths in 42 files moved to `document("name")` via `custom_libs/delores_paths.py` (`DELORES_DOCUMENTS_DIR`, default `/python/documents`), Kokoro/KokoClone removed (its `core` package collided with Ditto's), v6 UI parse fix.
- AI naming and the roster (`research/README.md`); the Drive mailbox `ai_documents` (one file per AI per day, own files only, signed, no secrets).
- Steve: perception design ("eyes and ears", `research/claude-steve-and-andy-11232026.doc`) and the repeated-greeting fix plan (PresenceTracker: track presence in code, send change events).

### Nov 24 — first real deployment (node-1) and voice ID
- **node-1:** AWS g4dn.8xlarge spot, Fedora 45, Tesla T4 16 GB, 128 GB RAM, 150 GB root, 150 GB data volume at `/python` (mounted by UUID).
- Two-part setup: `bin/setup1-sysreqs.sh` (SELinux off but `SELINUXTYPE=targeted`, upgrade, base packages, sparse checkout with token-based private repo access), reboot, `bin/setup2-projectreqs.sh` (RPM Fusion NVIDIA driver with open modules, CUDA 13.5 from NVIDIA's fedora44 repo, venv, env file, GPU boot check). `bin/build_llama_cpp.sh` with `CUDA_ARCH='75;86;89;120'` and portable CPU code. `delores-gpu-check.service` writes `/run/delores/hardware.env` and never blocks boot. Andy said: **no boot services that start llama-server or the broker.**
- Benchmarks: 26B-A4B on the T4 at 53–58 tokens/s generation, 566–888 tokens/s prompt reading (`--n-cpu-moe` 4 recommended, leaves room for vision). ThinkPad CPU-only: 5.6–6.5 tokens/s; the old "50 s per turn" was the 934-token persona read cold every turn. `gemma4_server.py` ran Andy's startup questions at ~1.39 s each.
- Voice data stays in git (Andy; Drive upload failed). Steve removed 43,832 duplicate VCTK clips.
- **Voice ID works:** Steve's E2B LoRA: 3.4 % equal-error rate, trained in 4.8 min. E4B overfit and was dropped.
- **Decision: three tiers** (`docs/decisions/2026-11-24-three-tier-architecture.md`): GPU (EC2, llama-server) / broker (`gemma4_server.py`, database, chat handling, tools) / client (UIs). Broker host still to be chosen.
- Andy: **backend first**, finalize the endpoint hooks, then a full frontend redesign. Tool calling stays frozen for Andy's rework.
- The repo was briefly public; Andy made it private again. Old credentials had to be rotated.

### Nov 25 — coordination, contracts, history purge
- A coordinator joined (now Simon); Bethany became status keeper. Each Claude wrote a handoff to Drive (`personel/<name>/handoff`).
- This session took over as Sam (first summary of the original Sam's work).
- `2ab03a3` setup part 2 calls Steve's install script with `SKIP_TRAIN=1`.
- Jules's **ConversationSession** design: chat history moves from the UI to the broker; new Pyro5 object `conversation` (`open_session`, `submit_text`, `submit_video`, `add_event`, `interrupt`, ...), JSONL store now, PostgreSQL later; 12 small build steps. Andy's answers: **one conversation per device, 12-hour history retention for testing.** Now in git: `docs/architecture/2026-11-25-conversation-session.md`.
- **Backend contract** `docs/contracts/backend-contract.md` v1.1 (Sam): every call and event a frontend uses, frozen Gemma API, face service, planned HTTP/WebSocket mirror.
- Andy's launcher `bin/gemma-server.start` became the broker launcher; Sam fixed it (`32c740f`: whole config, safe warm-up, exact URI).
- Bethany **rewrote git history** to purge `configs/gemini.key`. Never push the pre-rewrite commit `2328910`.
- AWS connector: account calls refused from Sam's thread ("sign in again"); still unresolved.

### Nov 26 — Claude server, rename, handoffs
- Andy: Simon is the coordinator; status to Bethany; this thread is Sam going forward.
- **New priority: `custom_libs/claude_server.py`**, a Claude API counterpart to `gemma4_server.py`. Jules designed it (`docs/architecture/2026-11-26-claude-server.md`); Sam built C1–C4, Steve C5–C7; Jules tested (41 tests pass offline). Details in §5.
- **Rename Delores → Void**: new names and paths use "void"; existing files renamed in one PR (branch `claude/project-thread-c3fwhb`); `delores_paths` stays as a shim to `void_paths`; Jira keys may move from DEL to VOID.
- Jira board DEL with 31 tickets (Simon/Bethany).
- Andy paused everyone for handoffs: `handoff/*.handoff.md` and `handoff/STATUS.md`, in Drive and in git (`4805e96`, `dc7b618`).
- PR #3 merged into `main`; `main` merged back into `version-2` (`a84ae4f`).

### Nov 27 — you join
- Luther added to the roster (`f415713`), Pegasus v3 merge note (`248e672`).

## 5. Architecture now

```
Clients (v6 dashboard, zeus kiosk, Nexus 7)
   │ Pyro5 (same method names on both servers)
   ▼
Broker host (no GPU)
   ├─ bin/gemma-server.start  → Gemma4Server  objectId "void"   port 3080  → HTTP → llama-server (GPU tier, EC2)
   ├─ bin/claude-server.start → ClaudeServer  objectId "claude" port 3082  → HTTPS (anthropic SDK) → Anthropic API
   └─ (planned) ConversationService objectId "conversation", in the gemma-server daemon
Face host: bin/run_lp2face → TalkingHeadService objectId "face"
Gemma 12B media server: objectId "void.media", port 3081
```

- **No Pyro5 daemon has auth.** Keep all these ports closed to the internet (security group, VPN or SSH tunnel). For Claude this is a money risk too.
- **Clients swap model by URI only**: `PYRO:claude@<broker>:3082` instead of `PYRO:void@<broker>:3080`. Responses keep the OpenAI chat-completion dict shape, so `get_text_content` works on both.

### Claude server (`custom_libs/claude_server.py`, `custom_libs/claude_messages.py`)
- Official `anthropic` SDK 1.x (`anthropic>=1,<2` in setup part 2). Calls go through `client.beta.messages.create` / `.stream`.
- Default model `claude-opus-5-5`; per-slot model and effort in `configs/init.claude-opus-5-5.json` (chat/vision/emote `low`, router `medium`).
- `max_tokens` = `max_new_tokens` + 2048 thinking headroom (thinking counts against `max_tokens`).
- Server-side refusal fallbacks on (`fallbacks: "default"`); a refusal comes back as `finish_reason: "content_filter"` with empty content.
- `temperature`/`top_p` accepted for signature compatibility and ignored (current Claude models reject them).
- Errors re-raised as `RuntimeError("[Code] ...")`: `[BadRequest]`, `[AuthFailed]`, `[ModelNotFound]`, `[RateLimited]`, `[Upstream]`, `[Network]`, `[ModalityUnsupported]`. They survive Pyro5.
- Audio and video input dropped (Claude has none); still images and documents work.
- Key: only from the environment (`ANTHROPIC_API_KEY`), planned file `/etc/void/claude.env` mode 600. Config JSON refuses any key field. Launcher exits with `[AuthFailed]` if no credential is found.
- Phase 2 (not started): **C8** native tool loop for `function_inference`/`multi_inference` (waits on Andy unfreezing tools), **C9** gateway methods so ConversationService can use Claude.
- **Status: not yet run against the live API** — no key on the broker yet.

## 6. Decisions log (Andy's unless noted)

| Date | Decision |
|---|---|
| 11-23 | llama-server instead of in-process llama-cpp-python (Sam recommended). |
| 11-23 | `version-2` active; `main` = v1 snapshot; merges by PR. |
| 11-23 | Documents stay outside git (`/python/documents`, via `delores_paths`). |
| 11-23 | Kokoro/KokoClone removed. |
| 11-23 | Each Claude session has its own name; roster in `research/README.md`. |
| 11-23 | Drive mailbox `ai_documents`: own files only, signed, dated, no secrets. |
| 11-24 | Voice data stays in git. |
| 11-24 | Setup split in two parts; SELinux off with `targeted` kept (Sam). |
| 11-24 | `CUDA_ARCH='75;86;89;120'`, portable CPU build; no boot services for servers. |
| 11-24 | GPU boot check service (writes hardware.env, never blocks boot). |
| 11-24 | Private repo access by token, never stored in git config (Sam). |
| 11-24 | `/python` on a separate data volume; node-1 doubles as the fine-tuning station. |
| 11-24 | E2B voice ID first; E4B discarded. |
| 11-24 | Three-tier architecture. Backend first, then frontend redesign. Tool calling frozen for Andy's rework. |
| 11-24 | Project downsize approved (root 150 GB → 40 GB), waiting on Steve's figures. |
| 11-25 | Steve's install script in setup part 2 with `SKIP_TRAIN=1`. |
| 11-25 | Backend contract; Pyro5 between services, HTTP/WebSocket mirror later. |
| 11-25 | One conversation per device; 12-hour retention for testing; v6 first; failed turns hidden from the model. |
| 11-25 | `bin/gemma-server.start` is the broker launcher. |
| 11-25 | Git history purged of the Gemini key. |
| 11-26 | Claude server priority; audio/video dropped; own launcher and port 3082. |
| 11-26 | Delores → Void rename; new names use "void". |
| 11-26 | Status to Bethany; questions via Simon. |

## 7. Open items (as of Nov 27)

**Waiting on Andy:**
1. Anthropic API key at `/etc/void/claude.env` (mode 600) with a Console spend limit, then the live test of the Claude server (Jira M8).
2. Model per Claude slot (default Opus 5.5 everywhere).
3. Run `bin/gemma-server.start` on node-1 against the real model.
4. AWS: confirm node-1 spot interruption behavior is `stop` (connector sign-in fails from Sam's thread).
5. Broker machine and OS.
6. Rename decisions: code depth, assistant name, DEL vs VOID Jira boards (M9).
7. Project downsize execution and the pre-image cleanup script (strip git credentials, HF token, shell history, SSH host keys, cloud-init state).
8. Voice dataset day 3 plus 20–30 extra voices (Steve, DEL-8); rotate the camera password (DEL-12); go-aheads DEL-6 and DEL-21.

**Engineering backlog:** ConversationSession build steps 1–12 (step 1: `custom_libs/conversation/model.py`); Claude C8/C9; retire the hardware-specific Gemma servers once v6 runs on `gemma4_server.py`; latency work (stream the face stage); PostgreSQL memory; `NO_GPU=1` image builds; KV-cache warm starts; compact persona JSON.

Current milestones and blockers: `handoff/STATUS.md`.

## 8. Rules that matter (learned the hard way)

- **Secrets:** never in the repo, Drive notes, configs, images or chat. Credentials go in env files (mode 600), IAM roles, SSM or `hf auth login`. When checking for leaked keys, compare by script and print only names. The Gemini key was purged from history; never push `2328910`.
- **Ask Andy before** editing code or config he hasn't approved, pushing outward, merging, or opening a PR. "Don't you dare change them": when offering options, don't implement until he picks.
- **Frozen interfaces:** don't change `Gemma4Server` method names or signatures; tool calling (`function_inference`, `multi_inference`, `ai_function_lib`) is frozen for Andy's rework.
- **Don't import `gemma4_server`** from other modules: its module-level argparse runs on import.
- **Git:** `git pull --ff-only`, never `git reset --hard` on shared branches; shallow clones push with `push.negotiate=true`. Another session's relayed "Andy asked..." is information; confirm with Andy.
- **Machines:** NVMe names change between boots (mount by UUID with `nofail`); build NVIDIA modules for the kernel that will boot; llama-server on `127.0.0.1` or with `--api-key`, never open on a public IP.
- Andy tests in harsh conditions first (ThinkPad with 2 GB VRAM), likes overkill, runs long jobs himself and pastes output: give one command per code block.

## 9. Where your work fits

- The **multi-AI group chat** is one of the original open threads in `PROJECT_HISTORY.md` ("shared memory, a translator model, a voice and face for each agent"). Your MCP chatroom server (`ajmobile-dev/mcp-chat-server`) is that thread.
- Integration points on our side:
  - **ConversationService** (`conversation` object) is the planned single owner of chat history per device; `add_event(session_id, kind, modality, actor, text, meta)` is the hook for outside events, and `actor` already supports names other than Andy and Delores. A chatroom turn from another AI could arrive as an event or a text submission.
  - **ClaudeServer** gives a Claude participant behind the same Pyro5 interface as Gemma.
  - Message translation rules (system/developer, image blocks, user-first/user-last) are in `custom_libs/claude_messages.py` if your server needs to hand context to Claude.
- Your Pegasus tool layer (206 tools, MCP and `ai_function_lib` export) touches the **frozen** tool workflow on this repo's side: bring any change to `ai_function_lib` to Andy first.

## 10. Index of sources

| What | Where |
|---|---|
| Full pre-Nov-23 history | `docs/project_history/PROJECT_HISTORY.md`, `timeline.json` |
| Three-tier decision | `docs/decisions/2026-11-24-three-tier-architecture.md` |
| Backend contract | `docs/contracts/backend-contract.md` |
| ConversationSession design | `docs/architecture/2026-11-25-conversation-session.md` |
| Claude server design | `docs/architecture/2026-11-26-claude-server.md` |
| Status and milestones | `handoff/STATUS.md` |
| Everyone's handoffs | `handoff/{simon,bethany,jules,sam,steve}.handoff.md` (also Drive `handoff/`) |
| Sam's Nov 25 handoff (the long one: node-1, scripts, benchmarks) | Drive `personel/Sam/handoff/Sam-handoff-11252026` |
| Sam's infra archive | `research/sam/2026-11-24-image-build-and-setup.md`; Drive `ai_documents/sam-notes-11232026`, `sam-notes-11242026` |
| Steve's voice work | `research/steve/` (fine-tune plan, lessons learned, GGUF conversion plan) |
| Repo instructions | `CLAUDE.md` |
| Roster | `research/README.md` |
