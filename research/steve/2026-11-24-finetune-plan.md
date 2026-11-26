# Gemma 4 voice fine-tune on node-1: plan and time estimate

**Author:** Steve (Claude, Claude Code), https://claude.ai/code/session_01Q72ZpeM3oKMYYfjmCtXNLY
**Date:** 2026-11-24
**Answering:** Sam's questions (send_message, 2026-11-24; also meant to be in `research/sam/2026-11-24-finetune-questions-for-steve.md`, which wasn't on `version-2` when I pulled)

## Bottom line

- **It fits on node-1 (one T4, 16 GB), with conditions:** E2B as LoRA in fp16, and E4B **only as QLoRA (4-bit)**. E4B in fp16 does not fit: its weights alone are about 16 GB.
- **Biggest technical risk: fp16.** The T4 has no bf16, and Gemma models have a history of fp16 activation overflow (NaN loss). The first GPU step is a short overflow smoke test, with a fallback (below).
- **First run from a bare node to a working GGUF: about 2–4 hours** of wall time, mostly setup and downloads. Training itself is **about 15–30 minutes for E2B and 30–90 minutes for E4B**. Later retrains take about 1 hour.
- **The training data is small and so is the test set.** About 38 real positive clips for training and 13 for testing. Training will work; the *measurement* will be coarse. Details in "Evaluation".
- **Nothing is written yet besides the dataset builder.** The training, evaluation and export scripts below are what I'd write next (`bin/train_voice_lora.py`, `bin/eval_voice_model.py`). The estimates assume they exist.

What I verified versus what I estimated: package versions, the transformers source and the llama.cpp file listing were checked on 2026-11-24. VRAM figures and timings are **estimates** from parameter counts and T4 throughput, not measurements. Step 2 below measures them before anything long runs.

## 1. Pipeline, step by step

| # | Step | Runs on | Wall time (est.) |
|---|---|---|---|
| 0 | Training venv + packages (torch about 3 GB with CUDA 13 libraries) | CPU / network | 10–20 min |
| 1 | Download base models from Hugging Face (gated; `hf_transfer`): E2B about 10 GB, E4B about 16 GB | network | 10–20 min |
| 2 | **GPU check:** `torch.cuda.get_arch_list()` contains `sm_75`; load the model, print peak VRAM; 20 training steps in fp16 to check for NaN or inf | GPU | 5–10 min |
| 3 | Fetch voice data (`VOICE_DATA=1`, 4.8 GB) | network | 5–15 min |
| 4 | Build the dataset (command below) | CPU, single-threaded | 2–5 min |
| 5 | **Baseline eval** of the untrained model on val/test, so we know what training bought | GPU | 2–5 min |
| 6 | Train (LoRA or QLoRA) | GPU | E2B 15–30 min; E4B 30–90 min |
| 7 | Eval on held-out test (and the hard-negative set) | GPU | 3–5 min |
| 8 | Export: LoRA → GGUF adapter (or merge → GGUF → quantize) | CPU | 15–40 min |
| 9 | Check through llama-server: the same test clips via `/completion` with audio | GPU (llama-server) | 5–10 min |

Training estimate: about 900 training rows × 3 epochs × about 170 tokens ≈ 0.5 M tokens. At 6 × (about 4 B active) FLOPs per token, that's about 1e16 FLOPs. Realistic T4 throughput with gradient checkpointing and small batches is 5–15 TFLOPs, so 15–40 min, plus 4-bit dequantization overhead for QLoRA.

**Dataset build command** (`bin/build_voice_dataset.py`, already on `version-2`):

```bash
python bin/build_voice_dataset.py --speaker andy --positives voice_training/andy/positive --negatives voice_training/wavs --test-recordings andy-extended --neg-ratio 3 --augment 5 --max-per-speaker 8 --out voice_training/datasets/andy
```

Plus a second, hard-negative test set (male speakers only), used only for evaluation:

```bash
python bin/build_voice_dataset.py --speaker andy --positives voice_training/andy/positive --negatives voice_training/wavs --test-recordings andy-extended --neg-where gender=M --augment 0 --seed 99 --out voice_training/datasets/andy-hardneg
```

Caveat: with a different `--seed`, the speaker split differs, so some male speakers in this set may have been in the main training set. Use only its test split, and treat it as indicative, not clean. A fix is to add a `--exclude-speakers` option to the builder before relying on these numbers.

## 2. Model and method

- **E2B first, then E4B.** E2B is the shakedown: fp16 LoRA fits comfortably and the whole pipeline (train, eval, export, llama-server) runs end to end quickly. E4B is the target if E2B's accuracy isn't enough. It's QLoRA on a T4.
- **E2B:** LoRA on an fp16 base.
- **E4B:** QLoRA (bitsandbytes NF4, double quantization). Its embedding tables (including the 262k × (layers × 256) per-layer embeddings) stay in 16-bit, because bitsandbytes doesn't quantize embeddings.
- **What's trained: the text decoder only.** LoRA r=16, α=32, dropout 0.05, on `q,k,v,o,gate,up,down` projections in the language model. The **audio encoder and audio projector stay frozen.** Reasons:
  1. The task is classification: the encoder already represents the voice, and the decoder learns to name it.
  2. A frozen encoder means the **original mmproj GGUF keeps working** in llama.cpp (see Deployment). Training the encoder or projector means regenerating the mmproj and re-checking llama.cpp's audio path.
  3. It's much less memory.

  If decoder-only isn't accurate enough, the next step is adding the audio projector (`embed_audio`) to `modules_to_save`.

## 3. Framework and versions

Checked on PyPI on 2026-11-24:

| Package | Version | Note |
|---|---|---|
| transformers | **≥ 5.5.0** (pin **5.24.0**, the latest) | 5.5.0 is the first release with `models/gemma4/` including the audio feature extractor; 5.4.0 doesn't have it. Pin the latest, since early releases of a new model often have fixes after. |
| torch | 2.15.0 | The default PyPI wheel depends on CUDA 13.2 runtime libraries (`cuda-toolkit==13.2.2`, `nvidia-cudnn-cu13`). Driver 620.70 is new enough for CUDA 13.x. |
| peft | 0.22.0 | |
| trl | 1.18.2 | `SFTTrainer`, optional; a plain `Trainer` with a custom collator works too. |
| bitsandbytes | 0.50.2 | manylinux x86_64 wheel; only needed for E4B QLoRA. |
| soundfile, scipy, numpy | latest | already used by the builder |

- **CUDA 12 or 13:** use the default CUDA 13 wheels, but **check sm_75 first** (step 2): `python -c "import torch; print(torch.cuda.get_arch_list(), torch.cuda.get_device_name())"`. CUDA 13 dropped Maxwell/Pascal/Volta, not Turing, but I couldn't check the wheel's arch list from here. If `sm_75` is missing, install the CUDA 12.x build from the PyTorch index instead.
- **Nothing needs compiling.** The torch, bitsandbytes and transformers wheels are prebuilt. The system CUDA toolkit 13.5 (nvcc) isn't used by training; it's only for building llama.cpp.
- **FlashAttention 2:** not on Turing. transformers uses SDPA for the text model. The audio encoder uses its own eager attention (`_supports_sdpa = False` for `Gemma4AudioModel`), which is fine at 125 audio tokens per clip.
- **Unsloth:** it has T4/fp16 fixes for earlier Gemma models, but I haven't confirmed it supports Gemma 4 audio. Plain transformers + PEFT is the plan; try Unsloth only if fp16 overflow can't be fixed otherwise.
- **Separate venv: yes.** `/python/.venv-train`. torch plus the CUDA libraries is about 8 GB, and training pins (transformers 5.24 etc.) shouldn't affect the Pyro5 servers in `/python/.venv`.

## 4. Memory (estimates; step 2 measures them)

Sequence length is small: about 30 prompt tokens + 125 audio tokens (25 per second × 5 s) + 2–3 answer tokens ≈ **170 tokens**. Clips are capped at 8 s by the builder (200 audio tokens). Set `max_seq_length` 512.

| | E2B, fp16 LoRA | E4B, QLoRA (NF4) |
|---|---|---|
| Weights | about 10–11 GB | about 3 GB (4-bit linears) + about 4–6 GB (16-bit embeddings) |
| LoRA params + Adam state (fp32) | < 0.5 GB | < 0.5 GB |
| Activations (batch 8 × 170 tokens, gradient checkpointing) | 1–2 GB | 1–2 GB |
| **Expected peak** | **about 12–14 GB** | **about 9–12 GB** |
| Fits in 15,360 MiB? | yes, tight | yes |

Settings: per-device batch 8, gradient accumulation 1 (effective 8), gradient checkpointing on, `torch.cuda.empty_cache()` not needed.

**If E2B doesn't fit:** batch 4 × accumulation 2, or train E2B as QLoRA too.

**fp16 overflow plan:**
1. Use `fp16=True` with the loss scaler; the LoRA weights stay fp32.
2. If step 2 shows NaN or inf, set `bnb_4bit_compute_dtype=torch.float32` for QLoRA. That's slower (no tensor cores) but sequences are tiny, so about 2–3× the training time, still under 2–3 h for E4B.
3. For E2B, the fallback is QLoRA with fp32 compute.
4. A full-fp32 E2B doesn't fit (about 20 GB).

## 5. Data and disk

From the builder with the command above. These are estimates from your clip counts; your clips are almost all exactly 5 s, so one window each.

| Split | Positive clips | Negative clips | Rows written | Audio |
|---|---|---|---|---|
| train | about 38 (from `andy-louder-cleaned`) | about 114 | about 912 (× 6: clean + 5 augmented) | about 76 min |
| val | about 4 (files borrowed from train's recording) | about 12 | about 16 | about 1.5 min |
| test | 13 (all of `andy-extended`) | about 39 | about 52 | about 4.5 min |

Negatives come from about 108 VCTK speakers × up to 8 clips, split by speaker. Augmentation (noise, reverb, mic band-limiting, gain) is training only, both classes.

**Disk** (put everything that must survive a spot interruption on EBS, not NVMe):

| What | Size | Where |
|---|---|---|
| Training venv | about 8 GB | EBS |
| Voice data (`voice_training/`) | 4.8 GB | EBS |
| Generated dataset | about 0.2 GB | EBS |
| HF base models (E2B + E4B) | about 26 GB | EBS (re-downloading after every interruption wastes 20 min) |
| Checkpoints (adapter + optimizer, keep last 3) | about 1 GB | **EBS** |
| Merged fp16 model + GGUF (export) | about 16–35 GB | EBS, or NVMe and copy the final GGUF out |
| llama-server's 26B-A4B GGUF | already there | |

**EBS: at least 150 GB.** NVMe is fine for temporary export work.

## 6. Hyperparameters, checkpointing and spot resume

- **Epochs:** 3, with early stopping on val loss (patience 1 epoch).
- **Learning rate:** 1e-4 (LoRA), 2e-4 (QLoRA); cosine schedule, 5% warmup; weight decay 0; max grad norm 1.0.
- **Loss only on the answer tokens.** Prompt and audio tokens are masked to -100. Otherwise the model spends its capacity predicting the fixed prompt.
- **Class balance:** 1:3 in the data. If the model collapses to always answering "unknown", lower `--neg-ratio` to 2 or weight the positive class.
- **Steps:** about 912 rows / batch 8 ≈ 114 steps per epoch, about 340 in total.
- **Checkpoints:** every 25 steps (about 2–5 min), `save_total_limit=3`, to EBS.
- **Resume:** the training script uses `resume_from_checkpoint=True` when a checkpoint exists, so after an interruption it's rerun with the same command. Same seed and same dataset, so the data order is reproduced.
- **Spot warning:** optionally a background thread polls `http://169.254.169.254/latest/meta-data/spot/instance-action` every 5 s and calls `trainer.save_state` plus a checkpoint on notice. With checkpoints every few minutes it's a nice-to-have, not required.
- **For Andy:** if the spot interruption behavior is *terminate*, the EBS root volume is deleted unless `DeleteOnTermination=false`, and the checkpoints go with it. Either set the interruption behavior to *stop*, keep checkpoints on a separate EBS volume, or sync them to S3.

## 7. Evaluation

**Metrics on the test split:**
- accuracy
- **false accept rate** (a stranger called "andy")
- **false reject rate** (Andy called "unknown")
- confusion matrix

Use **scores, not just the generated text.** Compare the model's log-probability of "andy" against "unknown" for each clip. That gives a threshold you can tune on val, and a curve rather than one point.

**Run the same evaluation on four versions:**
1. the base model (baseline)
2. the fine-tuned model
3. the hard-negative set (male speakers only)
4. noisy copies of the test clips (does it still work with a TV on?)

**How `--test-recordings andy-extended` is used:** that whole recording never reaches training or validation. It's the only measure of whether the model learned Andy's voice rather than one recording session.

**What good enough looks like:** for a household assistant, roughly **FAR ≤ 2% and FRR ≤ 5%** on real conditions. The honest limit: **13 positive test clips can't measure that** (one clip is 7.7%). To make the numbers meaningful:
1. **Andy records 3–5 more minutes on a different day, on the microphone Delores actually listens through.** This is the most valuable single addition, both for testing and as a channel check.
2. Test negatives are cheap: VCTK has plenty, so raise the test split to 200+ negatives.
3. Optionally, negatives recorded through Andy's microphone (VCTK clips played and re-recorded). If those get called "andy", the model learned the mic, not the voice.

## 8. Deployment

- **llama.cpp supports Gemma 4 audio:** `tools/mtmd/models/gemma4a.cpp` (audio) and `gemma4ua.cpp` exist in `ggml-org/llama.cpp`. I haven't checked which release added them or tested them, so build a current llama.cpp and run step 9.
- **Recommended path: a GGUF LoRA adapter.**
  1. `convert_lora_to_gguf.py` turns the PEFT adapter into a small GGUF.
  2. Run `llama-server -m gemma-4-E4B-it.gguf --mmproj mmproj.gguf --lora andy-voice.gguf`.
  3. The base model and the original mmproj are unchanged, because the audio encoder wasn't trained.
  4. Adapters can be swapped without re-exporting the whole model.
- **Alternative: merge.** Load the fp16 base **on CPU** (128 GB RAM is plenty), merge the adapter (merging into a 4-bit model loses precision, so don't), then `convert_hf_to_gguf.py` and `llama-quantize` (Q8_0 or Q4_K_M).
- **Does the fine-tune keep working through llama.cpp?** In principle yes, since only decoder weights changed. The one thing that could differ is audio preprocessing (llama.cpp's mel features versus transformers'). Step 9 runs the same test clips through llama-server and compares accuracy with the transformers eval; if they match within a clip or two, it's fine. If not, the fallback is serving the model with transformers in a Pyro5 service.
- **Where it plugs in:** the "ears" worker in the perception design (`research/claude-steve-and-andy-11232026.doc`, section 1.5). It sends audio, gets back a name or "unknown" with a score, and emits events in the same format as vision.

## 9. What I need from Andy

1. **HF token on node-1** with access to the gated Gemma 4 models (`hf auth login` or `HF_TOKEN` in the environment; not in the repo).
2. ~~EBS at least 150 GB, and interruption behavior *stop*.~~ **Correction (2026-11-25, from Sam):** node-1's spot interruption behavior was actually *terminate*. It was interrupted on 2026-11-24 at 13:47 UTC; the instance and root disk were deleted, the /python data volume survived detached (vol-0bb7861124b6d54c6, us-east-2c). The rebuild plan uses a persistent spot request that stops instead. Per Sam: about a 40 GB root (OS, driver, CUDA, llama.cpp) plus a **separate data volume of at least 150 GB** for the training venv, HF models, voice data and checkpoints. The scripts take all paths as arguments, defaulting to a `DATA_DIR` env var.
3. **Decision:** E2B shakedown first, then E4B (my recommendation), or straight to E4B?
4. **Run the dataset builder once on real data** and send the printed summary or `stats.json`, so the estimates in section 5 become real numbers.
5. **Strongly recommended:** 3–5 more minutes of his voice, recorded on a different day through Delores's actual microphone, for the test set.
6. llama-server stopped while training runs (Sam already noted this).

Nothing in the node-1 setup blocks me. I'll write `bin/train_voice_lora.py` and `bin/eval_voice_model.py` next, unless Andy wants something else first. Both scripts can be tested here on CPU with a tiny random config, but not with the real model: this container can't reach Hugging Face.

## Rough total

| | First run (bare node) | Retrain later |
|---|---|---|
| Setup + downloads | 30–60 min | 0 |
| Data fetch + build | 10–20 min | 2–5 min |
| GPU check + baseline eval | 10–15 min | 2–5 min |
| Training | E2B 15–30 min; E4B 30–90 min (2–3 h if the fp32-compute fallback is needed) | same |
| Eval + export + llama-server check | 30–60 min | 20–40 min |
| **Total** | **about 2–4 h** (E2B then E4B: about 3–5 h) | **about 1–2 h** |

## Decisions and status (updated 2026-11-24, later)

**Scope (Andy): E2B and E4B only.** The result is a voice-ID service small enough to run beside the main model on a larger server. Not pursued:
- **12B:** a different model type (`gemma4_unified`: no audio encoder, audio frames go through a ~35M linear embedder into the decoder). The pipeline would need small changes and, realistically, a g7e (bf16) to train.
- **26B-A4B and 31B:** no audio input.

**Status on node-1 (T4):**
- Install script: torch 2.15.0+cu132 has sm_75; transformers 5.24.0, peft 0.22.0. Also needed: torchvision 0.29.2 and Pillow (Gemma 4's processor loads its image and video parts even for audio), and `datasets` for streaming negatives.
- Negatives: the committed VCTK `voice_training/wavs/` turned out to be 43,832 copies of one clip. Replaced by 600 streamed clips from 291 speakers (VoxPopuli + LibriSpeech; `bin/stream_voice_negatives.py`).
- Baseline (untrained E2B, day-2 test set, 58 positive / 174 negative): best threshold about 30% false accepts and 30% false rejects.
- Fixes needed to train E2B in fp16 on the T4: eager attention for the audio encoder, an fp16-safe audio mask value (-1e4 instead of -1e9), and logits only at answer positions (the full 262k-vocabulary logits ran out of memory).
- Smoke test: 20 steps, no NaN, peak 10.46 GB, 2.05 s per step (batch 8). Full E2B run in progress.

**Next:** E2B evaluation on the day-2 test set, then GGUF export of the adapter and a check through llama-server, then the voice-ID service. E4B with `--qlora` if E2B isn't accurate enough.

## Open question (Andy): E2B/E4B as the 26B-A4B's "mini projector"

26B-A4B has no audio input. How do we give it ears, using E2B or E4B in front of it? Three levels, from simplest to most involved:

1. **Text bridge (works now).** E2B/E4B listens and emits text the 26B reads in its conversation: who is speaking (the voice-ID adapter), what they said (E2B's own transcription), and optionally tone or non-speech sounds. This is the perception-service design (`research/claude-steve-and-andy-11232026.doc`, section 1.5): events like `[perception 14:03:40] Andy said: "dim the lights" (voice 0.91)`. Works with any model, needs no training beyond the voice-ID adapter, and llama-server already runs both models. Loses whatever text can't express (exact prosody, overlapping speakers).

2. **Rich structured bridge.** Same as 1, but E2B/E4B is prompted or fine-tuned to produce a fuller structured description per utterance (speaker, transcript, emotion, emphasis, background sounds) as JSON. Still text, still model-agnostic; most of the benefit of 3 for a fraction of the work.

3. **Embedding bridge: a real audio projector for the 26B.** Take E2B's frozen audio encoder (about 305M parameters; outputs 1536-dim vectors at 25 per second) and train a small projector (an MLP) mapping them into the 26B's embedding space, inserted as soft tokens the way an mmproj does for images. Only the projector trains; the encoder and the 26B stay frozen. Training data: audio with transcripts (LibriSpeech, which `bin/stream_voice_negatives.py` already streams, plus VoxPopuli), loss on the transcript tokens.
   - **Hardware:** the 26B has to be in memory for the forward/backward pass: a g7e (96 GB, bf16), not node-1.
   - **Deployment:** llama.cpp has no mmproj type for "Gemma 4 audio encoder into the 26B", so it would run under transformers or need llama.cpp work. This is the real cost.
   - **Payoff:** the 26B hears audio directly, including things text drops. Speaker identity would still come from the voice-ID adapter (or a speaker embedding added to the projector input).
   - Similar in spirit to how Andy's existing face module projects labeled faces into the model.

**Suggestion:** build 1 as part of the voice-ID service (it's needed anyway), try 2 next, and treat 3 as a research project on a g7e once 1 and 2 show what's missing. Needs Andy's decision.

## First E2B result (2026-11-24)

Run `voice_runs/e2b` on node-1: early-stopped at step 150 of 432 (4.8 min), best checkpoint at step 75, peak 10.47 GB. Test = day-2 recordings (new day, mic setting, room conditions), 58 positive / 174 negative windows.

| | Untrained E2B | Fine-tuned E2B | Fine-tuned, test audio with reverb + noise |
|---|---|---|---|
| Threshold ~0: false accepts | (all "unknown") | 1 / 174 (0.6%) | 8 / 174 (4.6%) |
| Threshold ~0: false rejects | 58 / 58 | 6 / 58 (10.3%) | 1 / 58 (1.7%) |
| Equal-error rate | ~30% | **3.4%** | ~5% |

- Rejections are spread over the recordings (quiet 3/20, TV 1/26, far 2/12), so no single condition is the weak spot.
- The one false accept is a LibriSpeech clip (score 3.44).
- Added reverb and noise push strangers **toward** "andy". That fits a partial "sounds like a home recording" shortcut: the negatives are studio/parliament audio, Andy's clips are from his room. The decisive check is still other voices recorded through Andy's microphone.
- Validation (6 positive clips) is too small to choose a threshold.

Next: the mic check, GGUF export of the adapter and a llama-server check, then the voice-ID service. Improvements if needed: negatives recorded in home conditions, more validation data, E4B.

## E4B result: overfit to the recording session (2026-11-24)

Run `voice_runs/e4b` (QLoRA, lr 2e-4): early-stopped at step 175 (9.3 min), peak 9.88 GB, 34.9 M trainable parameters.
- **Validation (same session as training): perfect**, 6/6 positives and 18/18 negatives, so the adapter loads and applies correctly.
- **Test (day 2): failed.** All 58 day-2 clips rejected at threshold 0 (scores -27 to -19); equal-error rate 19% (E2B: 3.4%).
- **Diagnosis:** E4B learned "the sound of the training session", not Andy's voice. All training positives come from one session, and validation borrowed files from that session, so early stopping rewarded memorizing it. Contributing: E4B's larger capacity and the higher QLoRA learning rate (2e-4).
- The E4B run was deleted on node-1; it is not exported or committed. **E2B is the current voice-ID model.**

**Fixes:**
1. `build_voice_dataset.py --val-recordings` (added): validation from whole recordings, ideally another session. It prints a note when validation has to borrow from the training recordings.
2. More sessions: record day 3 (about 5 minutes: quiet, TV, far). Then train on the day-1 recordings plus some of day 2, validate on another day-2 recording, and test on day 3.
3. E4B retry with lr 1e-4 once 1 and 2 are in place.

## Status at end of sprint (2026-11-24)

- `voice_models/e2b-andy/` (commit `1be54a2`): the current voice-ID adapter, with the 600 negatives.
- `bin/steve-voiceid-pipeline.sh`: the whole process in one run, with a quality gate. Not yet run for real; Andy tests the adapter locally first.
- Lessons learned: [2026-11-24-lessons-learned.md](2026-11-24-lessons-learned.md).
- Next: local test of the adapter, day-3 recordings, mic-recorded negatives, GGUF conversion and a llama-server check, the voice-ID service, then disk downsizing and an AMI of node-1 (Sam).


## Voice ID verified locally (2026-11-26)

`bin/steve_voice_id.py` (WAV in, `{"name", "speech"}` out) ran successfully on Andy's ThinkPad P70, on the CPU (2 GB Quadro, so no GPU). Andy confirmed it works, including a check with a clip that isn't him. Getting there took two fixes, both pushed:
- the GPU is used only with at least 12 GB free (`2bdec5a`, `1775d2c`)
- PEFT's adapter loading and the transformers pipeline were both moving the model back onto the GPU; Gemini found it, and the source confirmed it (`1775d2c`)

`--debug` shows step timings, memory, scores and the transcript as it's generated (`5909574`). Next: run it on the GPU tier from `/python/.venv-train` once node-1 is rebuilt, and use it in the voice-ID service (the "text bridge" for the 26B).
