# 06 · 11-28 · MACBOOK SETUP, GEMMA4_SERVER HARNESS (B1–B8), CONVERSATION FRAMEWORK
Part 06/26 · as Luther

## A. MacBook (then r-mbp, now `macbook`)
- See part 03 for the specs and speeds. `/python` → /Users/python via /etc/synthetic.conf. Several home files were owned by user `rhiannon`; Andy got chown commands and I didn't bypass that.
- Scripts: `bin/start-apple_gemma-e2b`, `-e4b`; `bin/install-apple_gemma-service` (85e5d74) = LaunchDaemon `com.local.void-gemma`, MODEL=e4b default (Andy: E2B not smart enough), UserName python, port 8080, log ~/Library/Logs/void/gemma.log. ssh can't bootstrap launchd (error 5), so Andy ran it with sudo. Verified 64–75 t/s, image OK, auto-restart OK.
- The old LaunchDaemon `com.local.apple_gemma_server` (root, Pyro5 12B, deleted _venv3.12) was booted out by Andy; plist kept.
- Gemma 4 thinks first (reasoning_content), so a small max_tokens can return an empty reply.

## B. gemma4_server live harness (`bin/gemma4_server_harness.py`, bbe79d6)
- Starts `bin/gemma-server.start` (Pyro5, port 3091 then; later `--port 3190`) against a llama-server and calls 33 cases (later 42) through a Pyro5 proxy. Report: `research/luther/2026-11-28-gemma4_server-test-report.md`.
- First run vs Mac E2B: 26 pass, 6 fail, 1 error. After fixes (Andy approved all six): E4B 33/33, E2B 31/33 (accuracy only).
- Bugs fixed:
  - B1: Gemma 4 thinks under response_format despite enable_thinking false → empty content 8/10. Fix: `"thinking_budget_tokens": 0` per request (0/10).
  - B3: non-builtin exceptions cross Pyro5 as SerializeError.
  - B4: router direct_reply was optional → router JSON returned as the reply.
  - B5: emote needed a field hint.
  - B6: _CHAT_PENALTIES hurt video (2/6 vs 4/6).
  - B7: `os.system("clear")` in function_inference.
- Still open then: image_inference ignores persona/budget; audio in history pruned as camera frames; estimated_tokens_per_image 1024 vs ~110 real; huge latest message not handled; max_output_tokens never set. Video prompts must say "frames ... in order", or both models answer "not moving".

## C. Conversation framework (41d1382, 11-28)
- Andy: "separate the chat from the client, one instance per session, aware of system/user events, database-ready, embeddings later". Follows Jules's `docs/architecture/2026-11-25-conversation-session.md` (items 1–7) and Sam's `docs/contracts/backend-contract.md` §3. Guide: `custom_libs/conversation/README.md`.
- Decisions:
  - the gateway is a separate adapter (GemmaGateway), not new public methods on Gemma4Server (a class-wide Pyro5 expose would publish them);
  - generic `SessionConfig.facts` instead of household facts (Andy: "more generic");
  - embeddings in their own pgvector table `chat_embeddings` (vector 768, EmbeddingGemma), off until embed_url/VOID_EMBED_URL is set;
  - **Condenser** (Andy's idea mid-build): an oversized message (>50% of context) or persona (>35%) is streamlined by map-reduce through the model. The timeline keeps the original (meta.prompt_text); the persona is condensed once and cached.
- Registered by gemma-server.start as `PYRO:conversation`. JSONL logs in /python/data/conversations (gitignored). 39 offline tests; live harness 42/42 on Mac E4B.
- Correction (11-29): the first condenser lost 11 of 30 rules and the question. "Keeps every instruction" was an overclaim from a repetitive demo. After the fix: 30/30 ×4, but 23/24 for rules without numbers. Lesson: **test with inputs that can fail** (distinct facts, changed scenes), not repetitive demos.
- Frame cap = half the context (1,024 tokens/image budget). Asking the model for "NO CHANGE" fails 3/3, so only the newest 3 camera lines go in the prompt.
- `bin/conversation_live_check.py --llama-url ...` is the live check.
