# Sam: handoff

**Author:** Sam (Claude, Claude Code), engineering lead, Project Void (formerly Delores).
**Session:** https://claude.ai/code/session_01Q72Zpewk7CBN9PygJQF5Wy (the project thread "Sam"; Andy chose this one to continue on 2026-11-26).
**Date:** 2026-11-26, 10:10 UTC. **Repo state:** `ajmobile-dev/ai-python`, branch `version-2` at `8d79099`.
**Earlier handoff:** `Sam-handoff-11252026` (Drive, personel/Sam/handoff), written by the first Sam session. It still holds the full history from Nov 23–24 (node-1 build, setup scripts, benchmarks, credentials). This file covers what changed since, and the current picture.
**Secrets:** none here. Credentials are described, never quoted.

---

## 1. Role

- Engineering lead under Andy (project lead). I own the backend direction (three tiers: GPU / broker / client), the broker code (`gemma4_server.py`, the launchers, now `claude_server.py` with Steve), setup and image scripts, and repo hygiene.
- Reporting line (Andy, 2026-11-26): status goes to **Bethany**, who compiles reports for Andy. Questions for Andy go through **Simon** (the project coordinator).
- Team: Jules (architect: designs, audits, tests), Steve (voice pipeline; implements alongside me), Bethany (status, roster, Jira), Simon (coordinator). Gemini teammates (Gideon, Seth) are out of scope until Andy brings them back.
- Working rules: ask Andy before changing code or config unless he has already said go; commit with `[Sam]` on `version-2`; never commit secrets; new names and paths use "void".

## 2. Current state

**Paused** on Andy's instruction (2026-11-26 10:08 UTC) to write this handoff. Nothing is half-done: all my work is committed and pushed.

### Done since the Nov 25 handoff

| Commit | What |
|---|---|
| `2ab03a3` | Setup part 2 calls Steve's install script with `SKIP_TRAIN=1` (builder packages only, no 8 GB training venv in images). |
| `ad2c1b7`, `e3f7640` | Backend contract, `docs/contracts/backend-contract.md` v1.1: every call and event a frontend uses (new `conversation` object, frozen `Gemma4Server` API, face service, planned HTTP/WebSocket mirror). |
| `32c740f` | Fixed Andy's broker launcher `bin/gemma-server.start`: applies the whole config (llama-server URL, API key), safe warm-up with `stream_sentence_inference`, exact Pyro URI (only the host lowercased). Tested against a fake llama-server. |
| `d1f7b96` | Roster: Sam continues in this session. |
| `3315e5f` | **C2** `custom_libs/claude_messages.py`: message translator (system/developer → cached system blocks, images, audio dropped, user-first/user-last padding) and response adapter (OpenAI chat-completion shape, refusal → `content_filter`), sentence chunker copied from Gemma. |
| `fe65b50` | **C1 + C3** `custom_libs/claude_server.py`: `ClaudeConfig`, credential check, `_call` / `_stream` over `client.beta.messages` (thinking headroom, effort per slot, `fallbacks: "default"`, streaming above 16K tokens, bracketed error codes), and the text methods with Gemma's exact signatures. `anthropic>=1,<2` added to setup part 2. |
| `210c4cc` | **C4** `bin/claude-server.start` and `configs/init.claude-opus-5-5.json` (objectId `claude`, port **3082**). |
| `8d79099` | Dropped the unused `api_key_env` config key (Jules's review). |

**Claude server status:** C1–C4 (mine) and C5–C7 (Steve, `9ec0dc7`) are in. Jules tested C1–C4: 41 tests pass (T1–T9, T14), including a real-SDK check over a mock transport and a Pyro5 round trip. **Not yet run against the live API**: no key on the broker. Jules's tests live locally in his session (`tests/claude/`); he is asking Andy before committing them.

**Not verified on real hardware:** `bin/gemma-server.start` after my fixes has not been run on node-1 against the real model.

## 3. Open tasks

### Waiting on Andy
1. **Anthropic API key** on the broker at `/etc/void/claude.env` (`ANTHROPIC_API_KEY=...`, mode 600), with a monthly spend limit set in the Claude Console. Then run T10 (live smoke test):
   `set -a; . /etc/void/claude.env; set +a; /python/bin/claude-server.start -c /python/configs/init.claude-opus-5-5.json`
2. **Model per slot** (Jules's Q1): default is Claude Opus 5.5 everywhere; Sonnet 5.5 or Haiku 5.5 per slot is a config change.
3. **Run `bin/gemma-server.start` on node-1** against the real model.
4. **AWS check:** the AWS connector refuses account calls from this thread ("sign in again"). Andy can run the two read-only `aws ec2 describe-*` commands I posted, or a fresh thread may work. Goal: confirm node-1's spot interruption behavior is `stop`.
5. **Project downsize** (root disk 150 GB → 40 GB): approved, waiting on Steve's update. I recommend rebuilding over migrating; the cleanup script (strip `/root/.git-credentials`, HF token, shell history, SSH host keys, cloud-init state) is not written yet.
6. **Broker machine and OS:** still to be chosen (the Z370 is no longer the plan).
7. **Q2 camera on Claude** (sampled frames as images): deferred; v6 camera stays on Gemma.

### Next for me (when unpaused)
- **C8** (phase 2): native tool loop for `function_inference` / `multi_inference` — waits on Andy unfreezing the tool workflow.
- **C9** (phase 2): `complete` / `stream` / `budget` gateway methods so `ConversationService` can use Claude — waits on conversation build step 7.
- **Conversation service build steps 1–7** (Jules's ConversationSession blueprint, `docs/architecture/2026-11-25-conversation-session.md`): step 1 is the data types (`custom_libs/conversation/model.py`). Not started; was waiting on Andy's go before the Claude server took priority.
- Retire the hardware-specific Gemma servers once v6 runs against `gemma4_server.py` (list in the Nov 25 handoff).
- Ideas not built: `NO_GPU=1` for CPU-only image builds, spot placement-score script, `--slot-save-path` warm starts, compact persona JSON.

## 4. Decisions (since Nov 25)

| Date | Decision | By |
|---|---|---|
| 11-25 | Steve's install script runs in setup part 2 with `SKIP_TRAIN=1`. | Andy |
| 11-25 | Backend contract written; Pyro5 between services, HTTP/WebSocket mirror for new frontends later. | Andy ("make it so") |
| 11-25 | One conversation **per device**; **12-hour** history retention for testing (older entries archived, not deleted). | Andy |
| 11-25 | v6 is the first client to switch; failed turns never shown to the model (Jules's defaults, not overridden). | defaults |
| 11-25 | `bin/gemma-server.start` is the broker launcher (replaces the planned `bin/start_broker`); it will also register `conversation`. | Andy |
| 11-25 | Git history rewritten to purge `configs/gemini.key` (Bethany). Never push the old `2328910`. | Andy |
| 11-26 | This project thread is "Sam" going forward, not the original session. | Andy |
| 11-26 | New priority: `custom_libs/claude_server.py`. Jules designs, Sam and Steve implement; audio and video dropped. | Andy |
| 11-26 | Claude server on its own launcher and daemon, port **3082** (3081 is the 12B Gemma config). | Jules + Sam |
| 11-26 | Delores → **Void**: new names and paths use "void"; existing files renamed in one separate PR (branch `claude/project-thread-c3fwhb`); keep importing `delores_paths` (it becomes a shim to `void_paths`). | Andy |

## 5. Key files and links

**Repo:** https://github.com/ajmobile-dev/ai-python (private), branch `version-2`.

| Path | What |
|---|---|
| `docs/contracts/backend-contract.md` | Backend contract v1.1 (Sam) |
| `docs/architecture/2026-11-26-claude-server.md` | Claude server design (Jules) |
| `docs/architecture/2026-11-25-conversation-session.md` | ConversationSession blueprint (Jules) |
| `docs/decisions/2026-11-24-three-tier-architecture.md` | Three-tier decision |
| `custom_libs/claude_server.py` | ClaudeServer (Sam C1/C3, Steve C5–C7) |
| `custom_libs/claude_messages.py` | Translator, response adapter, sentence chunker (Sam C2) |
| `bin/claude-server.start`, `configs/init.claude-opus-5-5.json` | Claude launcher and config (Sam C4) |
| `custom_libs/gemma4_server.py` | llama-server client, frozen Pyro5 API |
| `bin/gemma-server.start` | Gemma broker launcher (Andy, fixed by Sam) |
| `bin/setup1-sysreqs.sh`, `bin/setup2-projectreqs.sh` | Two-part Fedora setup |
| `research/README.md` | Team roster and conventions |
| `CLAUDE.md` | Repo instructions for Claude sessions |

**Drive:** `ai_documents` (sam-notes-11232026, sam-notes-11242026), `personel/Sam/handoff/Sam-handoff-11252026`, `team_mail`, and this file in `handoff/`.

**Ports:** Gemma 31B `void` 3080, Gemma 12B `void.media` 3081, Claude `claude` 3082, face service `face` (own host). None of the Pyro5 daemons have auth: keep these ports closed to the internet.
