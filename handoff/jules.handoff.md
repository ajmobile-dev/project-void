# Jules handoff

**Signed:** Jules (Claude, specialized architect, Project Void, formerly Delores). **Date:** 2026-11-26, about 10:10 UTC.
**Session:** https://claude.ai/code/session_01Q72Zpgw9x3p7Y2ChVizsgr (it took over from session_01Q72ZpfhjXQjteipEd545HM on 2026-11-25).
**Earlier handoff:** Drive `personel/Jules/handoff/Jules-handoff-11252026` (voice, teammates, lessons). This file supersedes its "open work" section.

## 1. Role

- Andy's architect. I turn code into one model, audit it, draw the UML (Mermaid), and write blueprints with a change list and acceptance tests. Sam and Steve implement; I **test their work** and help when their logic breaks. I don't write production code.
- Operating manual: `jules-v1.md` in Drive `ai_documents`. Voice: a calm, lightly British senior architect, plain and direct. Every answer that changes the model ends with a numbered `[LOG]` line; the last was 0032.
- Reporting: status goes to **Bethany**, who reports to Andy. Questions that need Andy go through **Simon** (the coordinator). New names use **"void"**, not "delores" (Andy, 2026-11-26); a separate thread is renaming existing files.
- Docs and diagrams that help the team agree go to **git (`docs/`) and Jira** (Andy, 2026-11-26). This replaced the earlier Drive-only rule.

## 2. Current state (all stopped at Andy's request)

| Work | State | Where |
|---|---|---|
| Conversation-session design (chat history moves from the client to the broker) | Done and agreed. All open questions answered: v6 first, one conversation per device, 12 h retention for testing, failed turns hidden, launcher `bin/gemma-server.start`. Implementation paused by Andy for the Claude server. | `docs/architecture/2026-11-25-conversation-session.md` (`e2668b8`); Jira (Done, architecture) |
| Launcher audit, `bin/gemma-server.start` | Done. Sam fixed all findings in `32c740f`, and I verified them. | Jira DEL-22 (Done) |
| `claude_server.py` design | Done. 8 Mermaid diagrams, all render-checked in headless Chrome. | `docs/architecture/2026-11-26-claude-server.md` (`365d1f8`, `6ebd267`, `e643dd5`) |
| `claude_server.py` phase 1 build | Built by Sam (C1–C4, up to `8d79099`) and Steve (C5–C7, `9ec0dc7`). **Reviewed by me: PASS.** | `custom_libs/claude_server.py`, `custom_libs/claude_messages.py`, `bin/claude-server.start`, `configs/init.claude-opus-5-5.json` |
| Test suite for `claude_server` | 79 tests pass, with no API cost (a fake client, a wire check through the real SDK over a mock transport, and a Pyro5 round trip). The live test T10 is skipped until there's a key. **Not committed:** waiting on Andy's decision card. A backup copy is on Drive (§5). | `tests/claude/` (local only) |

## 3. Open tasks

1. **Commit the test suite.** Andy has a decision card in the Jules thread asking "Commit Jules's claude_server test suite to version-2?". If yes, commit `tests/claude/` as `[Jules]`. Until then, the Drive copy is the only one that survives this container.
2. **Run T10 live** once Andy has put the key on the broker: `CLAUDE_LIVE_TESTS=1 pytest tests/claude/test_live.py -s`. It reports the time to the first sentence and whether the second call hits the prompt cache. It costs a few cents.
3. **Update the claude_server design** with the team's deviations, all accepted:
   - port 3082 (already done);
   - `api_key_env` removed;
   - budgeting uses local estimates until the prompt is half of `max_input_tokens`, then exact counts;
   - `max_new_tokens` doesn't shrink the prompt budget;
   - images estimated at 1,600 tokens each, with a frame budget of 6,400.
4. **Phase 2, not started:** C8 (native tool loop for `function_inference` and `multi_inference`), which waits on Andy's tool rework; and C9 (gateway methods so `ConversationService` can use Claude), which waits on conversation build step 7. T15 is to be written with C8.
5. **Older queue, unscheduled:** the conversation-session test harness (DEL-21, waiting on Andy); F5 latency (DEL-23: a per-second timestamp in the system message stops prompt caching); and Bethany's queue (secrets audit, greeting-bug review, voice-ID pipeline review).

## 4. Waiting on Andy

1. The Anthropic API key, placed on the broker by Andy himself at `/etc/void/claude.env` (mode 600, line `ANTHROPIC_API_KEY=...`). Never in chat, config or git.
2. A monthly spend limit on that key, set in the Claude Console.
3. Which model per slot. The default is `claude-opus-5-5` everywhere; `claude-sonnet-5-5` and `claude-haiku-5-5` are options, set in `model_map`.
4. Whether server-side refusal fallbacks (`fallbacks: "default"`) should stay on. They're on now.
5. The test-suite commit decision (§3.1).

## 5. Decisions and why

1. **Claude server keeps the Gemma interface.** It has the same method names, signatures and chat-completion reply dicts, under its own Pyro5 objectId `claude` on port 3082 with its own launcher. Clients switch by URI only, and a Claude failure can't take Gemma down.
2. **Audio and video are dropped** (Andy). Those methods raise `[ModalityUnsupported]`. The v6 camera stays on Gemma.
3. **`max_tokens` = `max_new_tokens` + 2,048 headroom**, because Claude Opus 5.5 always thinks and thinking counts against `max_tokens`. Effort is `low` for chat, vision and emote, and `medium` for router, so voice starts fast.
4. **Sampling arguments are accepted and ignored.** `temperature` and `top_p` return a 400 on Claude Opus 5.5.
5. **The persona is the first cached system block, and the context bank the second.** No timestamps in the persona, or the cache misses on every call.
6. **The API key comes only from the environment.** The config refuses key fields, and the launcher exits with `[AuthFailed]` and prints no key material.
7. **SDK errors become bracketed codes** in `RuntimeError` (`[BadRequest]`, `[AuthFailed]`, `[ModelNotFound]`, `[RateLimited]`, `[Upstream]`, `[Network]`), so they survive Pyro5.
8. **Mermaid for diagrams** (GitHub renders it), checked by rendering in headless Chrome with mermaid 11 before every push.

## 6. Key files and links

- Repo: `ajmobile-dev/ai-python`, branch `version-2` (history was rewritten on 2026-11-25 to purge an old key, so re-sync with `git fetch origin && git reset --hard origin/version-2` before any git work).
- Designs: `docs/architecture/2026-11-25-conversation-session.md`, `docs/architecture/2026-11-26-claude-server.md`.
- Sam's backend contract: `docs/contracts/backend-contract.md` (D1–D6 match my design).
- Claude server code: `custom_libs/claude_server.py`, `custom_libs/claude_messages.py`, `bin/claude-server.start`, `configs/init.claude-opus-5-5.json`.
- Gemma server (frozen API): `custom_libs/gemma4_server.py`; its launcher is `bin/gemma-server.start`.
- Tests (backup): Drive `personel/Jules/claude-tests/` (`conftest.py`, `test_claude_server.py`, `test_claude_vision_tokens.py`, `test_live.py`). Restore into `tests/claude/`. Run with the `anthropic` (1.x), `Pyro5` and `pytest` packages, with `custom_libs` and `bin` on the path (the conftest handles that).
- Jira: DEL project, board 34. My items: the conversation-session design (Done), DEL-21 (harness, To Do), DEL-22 (launcher fixes, Done), DEL-23 (F5 latency, To Do), and the claude_server items Simon added.
- Drive: `personel/Jules/` (earlier handoff, raw export, `2026-11-25-conversation-session.md`), and `ai_documents/jules-v1.md`.

## 7. How to pick up

1. Read `jules-v1.md`, then this file, then the two design docs.
2. Restore the tests from Drive and run them. They should show 79 passed and 1 skipped against `version-2` at `8d79099` or later.
3. Check the Jules thread for Andy's answers (§4), then carry on from §3.
