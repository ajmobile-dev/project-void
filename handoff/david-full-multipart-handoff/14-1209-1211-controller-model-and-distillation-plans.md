# 14 · 12-09 → 12-11 · FROM-SCRATCH CONTROLLER MODEL + GEMMA DISTILLATION (plans only; nothing built)
Part 14/26 · as David · full numbers in gemini-in-requests/david-handoff.md §8 and §10.5

## A. Controller model (12-09)
- Andy: "BUILD A MODEL FROM SCRATCH FOR THE DASHBOARD THAT WILL EVENTUALLY REPLACE THE BROKER SO I CAN HAVE NEAR MODEL TO MODEL COMMUNICATION." Pretrain English only, then ALL his code and HIS DIRECTIVES. "I am DRIVEN. AND I WILL HAVE IT!!!" (not frustrated). "Dude... I want to see like a plan.. readable, with pictures." Runs on a g7e or his P-series, not mobile.
- Limits: vocab 32k–100k (tokenizer size; I misread it once as data size); ≤4B total, <500M active; leave room for attached models in shared context; MoE or plain PyTorch.
- **Recommended dense PyTorch 440.5M:** vocab 32,768 BPE (English + code, 256 reserved control tokens), d 1536, 16 layers, 12 q heads ×128, 2 KV heads (GQA), RoPE, SwiGLU 4096, RMSNorm, tied embeddings, ctx 8192 with 3 of 4 layers sliding 1024. 390.1M layers + 50.3M embeddings = 0.88 GB bf16 / 0.47 GB 8-bit / ~0.26 GB 4-bit. Small model, many tokens: 100B English (~227/param).
- **MoE alternative** (transformers 5.24.1 Gemma4TextConfig): d 1280, 24 layers (full attention at 6/12/18/24), 10/2 heads, shared MLP 960, 64 experts top-8 at 320, global_head_dim 128, hidden_size_per_layer_input 0 → 2.135B total / 483.9M active at vocab 49,152 (~2.11B/463M at 32,768), counted on the meta device.
- Andy's AI Studio script `bin/empty-gemma-model` (committed 9056394 by Andy) problems: 262k vocab (57% of "active"); a pointless gated download of 26B-A4B's config; **HF Gemma4 has NO load-balancing loss** (add Switch-style ~0.01 + router z-loss ~0.001 from output_router_logits); experts loop in Python (use grouped matmul).
- Dataset: FineWeb-Edu 40–100B; general code 3–6B (MoE path) with 20% English replay; Andy's /python code ×10–20 late (custom_libs ~1.0 MB ≈ 250k tokens; dashboard/facekit/speech ~140k), never keys/.cloudflared/dumps/face_ids/voice_ids; directives = CLAUDE.md, persona JSONs, team/working rules, Jira, open-items.md, bug-fixes.md, docs/architecture, chat_history, each rule also turned into example exchanges; controller phase = dashboard event→action pairs (needs an event log in v7 first).
- Compute (estimates, never measured; 12 nodes × 8 H100 assumed; H200 1.1–1.3×, B200 ~2×): dense at 40% MFU 40B tokens ~46 min, 100B ~1.9 h, ~3–5 h end to end; MoE at 25% ~6.9M tok/s, 100B ~4 h. Prep on 1–2 nodes (download 100–400 GB, tokenizer 20–60 min, 1-GPU smoke).
- Serve speeds (dense, 8/4-bit): H100 1,000+ tok/s (30–50 ms/decision); M1 Pro 150–250; zeus CPU 50–90.
- Broker replacement = the model as the decision layer (routing, sessions, tools, memory writes, summaries) + a thin runtime; later hidden states projected into Gemma (1536 → Gemma width).
- Build order: lock config + directives → tokenizer → corpus allow-list (Andy reviews the file list before anything leaves) → empty checkpoint → smoke → pretrain → event log → controller phase → serve.
- Open (Andy's): dense vs MoE; vocab 32,768/49,152/65,536; 40B vs 100B; dataset download approval; directives list.
- Plan page (MoE draft): https://claude.ai/artifact/9KsuYGUuRirNxT4xvLFDig, source `docs/plans/void-controller-plan.html` (a7707430cc). A rewind once reverted it; restored 12-10.
- Andy: the P-series cluster is his, offline; not in memory; don't search or question it. "dont bother searching memory... That work is intentionally" kept out.
- Jira zeus:8080: anonymous search gives 0 issues; ask Andy how he wants it read.

## B. 12-11 questions answered (no work)
- Can a model be built on English + the dictionary alone? (yes in principle, it needs real text, a dictionary isn't enough).
- Can a model take a GLB + mapping and generate an alternate mapping? Can a model dynamically generate facial-control code?
- Training Gemma-4 13B-A2B or E8B; shrinking an existing model (pruning, quantization); training a smaller model from a bigger one's outputs (distillation).

## C. Gemma distillation (standalone project, 12-11; "plan only for now")
- Teacher Gemma 4 26B-A4B frozen → student 440M dense English. Vocab = Gemma's 262k trimmed to a 32,768 English slice so teacher scores transfer (rare pieces byte-fallback; those positions CE only). Loss 0.5·CE + 0.5·T²·KL. Data 32B FineWeb-Edu + 8B teacher-written (20%). Stored top-32 scores (~5.1 TB per 40B tokens). On 12×8 H100: scoring 3.8 h, writing 2–3 h, training 46 min, ~9 h all stages. Build order starts with measuring vocab coverage, then a 60M rehearsal with and without the teacher.
- Check Gemma 4's license before any release (older Gemma terms made distilled models derivatives).
- Page: `docs/plans/gemma-distill-plan.html`, https://claude.ai/artifact/TgHKT4wJQ6UK1yRFRBoogK.
- Open (Andy's): teacher (26B vs E4B), student size, vocab, token budget, synthetic share, stored vs live scores, project home.
