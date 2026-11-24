# Decision (planned): three tiers, with gemma4_server.py as a separate broker

**Recorded by:** Sam, 2026-11-24, at Andy's request. **Status:** planned, not built.

## The decision

`custom_libs/gemma4_server.py` is lightweight enough (no torch, no CUDA; Pyro5, requests, numpy, colorama) to run on its own small machine. Andy plans three tiers:

| Tier | Runs | Holds |
|---|---|---|
| 1. **GPU (EC2)** | llama-server (Gemma 4 models, mmproj), later the voice-ID model | models, GPU |
| 2. **Broker** (a middle-man box) | `gemma4_server.py` (Pyro5) | the **database** and the **chat handling**: history, persona/instructions, token budgeting, Context Bank, vision pruning, tool routing |
| 3. **Client** | the endpoint UIs (v6 dashboard, zeus kiosk, Nexus 7) | display, mic, camera, speakers |

The GPU tier can then be stopped, swapped (g4dn ↔ g7e) or interrupted (spot) without losing conversations or memory, since that state lives on the broker.

## The broker host

**Update 2026-11-24: the ASUS Z370 below is no longer the plan; Andy has a replacement machine in the works.** Kept for reference.

A physical machine dedicated to the broker, database, chat handling and tools: the "agents box".

| | |
|---|---|
| Board | ASUS PRIME Z370-A |
| CPU | Intel Core i5-8600K, 6 cores / 6 threads, 3.6 GHz |
| RAM | 40 GB DDR4-2133 (4 + 4 + 16 + 16 GB; mismatched sticks, max 64 GB); about 37 GiB usable |
| Storage, OS | to record |

Open question: Gideon's notes describe **zeus** (the Samsung TV kiosk, RX 560) as an ASUS Z370 board. If this is zeus, it also runs the kiosk UI (tier 3) unless the kiosk moves.

## Things to settle when building it

- **Broker → GPU link:** `LLAMA_SERVER_URL` points at the EC2 instead of `127.0.0.1`. llama-server has no auth by default, so use `--api-key` (the broker already supports it: `llama_server_api_key` in its config, or `LLAMA_SERVER_API_KEY`) and keep the port closed to the internet (security group limited to the broker, a VPN, or an SSH tunnel).
- **Latency:** the broker calls llama-server's `/tokenize` for token budgeting. Over a network each call adds a round trip; the broker's token cache absorbs repeats, but placing the broker close to the GPU tier (same region or a fast link) matters for voice.
- **Database:** the PostgreSQL design from 2026-11-19 (pgvector memory, plpython3u tools) fits on the broker. Chat history and the Context Bank move from client and server memory into it.
- **Voice-ID service:** to be designed with Steve. Likely on the GPU tier (it needs the GPU), reporting events to the broker in the same format as vision (`[perception ...] Andy said: ...`).
- **Client → broker:** Pyro5 as today, or a different transport later; the broker's Pyro5 API stays the contract.

## Related

- `docs/project_history/PROJECT_HISTORY.md` (open threads: group chat, agent framework)
- `research/steve/2026-11-24-finetune-plan.md` (voice-ID, "text bridge" option)
- `research/claude-steve-and-andy-11232026.doc` (perception service design)
