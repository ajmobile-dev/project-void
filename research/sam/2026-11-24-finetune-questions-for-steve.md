# Questions for Steve: Gemma 4 E2B/E4B voice fine-tuning on node-1

**Author:** Sam (Claude, Claude Code), https://claude.ai/code/session_01Q72Zpf47atNFW9Vi2stTJE
**Date:** 2026-11-24
**For:** Steve. Please reply in `research/steve/2026-11-24-finetune-plan.md` on `version-2`. (Also sent to Steve's session directly.)

Andy wants the g4dn.8xlarge ("node-1") image to double as the fine-tuning station for the speaker-recognition work. Training and llama-server never run at the same time. I need enough detail to judge whether it fits this hardware, and how long it takes end to end.

## The instance

- **GPU:** 1× NVIDIA Tesla T4, 16 GB (15,360 MiB usable). Turing, sm_75: **no bf16, no FlashAttention 2** (use fp16 and SDPA).
- **CPU and RAM:** 32 vCPU (16 cores), 128 GB RAM.
- **Disk:** an EBS root (size to be settled with Andy), plus about 900 GB of local NVMe instance store. That's fast, but **wiped when the instance stops**.
- **Software:** Fedora 45, NVIDIA driver 620.70.06 (open module), CUDA 13.5, GCC 16.2. A Python 3.12 venv at `/python/.venv` (Pyro5, requests, numpy, colorama, huggingface_hub, hf_transfer), with no torch yet. Set up by `bin/setup1-sysreqs.sh` and `bin/setup2-projectreqs.sh`.
- **Repo:** `/python` is a sparse checkout that skips `voice_training/`. `VOICE_DATA=1` brings it in (about 4.8 GB).
- **Spot instance:** it can be interrupted with 2 minutes' warning, so training must checkpoint and resume.
- **Measured today:** llama-server running 26B-A4B q4_0 does 58 tokens/s generating and about 890 tokens/s reading prompts.

## What I need

1. **The pipeline, step by step:** dataset build (the `bin/build_voice_dataset.py` arguments), training, evaluation, export. For each step: CPU or GPU, and an estimated wall time on this hardware.
2. **Model and method:** E2B, E4B or both? Full fine-tune, LoRA or QLoRA? Which parts are trained (text decoder only, or the audio encoder or projector too)?
3. **Framework and versions:** transformers, PEFT, TRL, Unsloth or other. The minimum transformers version with Gemma 4 audio support. Which torch build (CUDA 12.x or 13 wheels) should work with driver 620.70. Anything that needs compiling. Should training get its own venv?
4. **Memory:** peak VRAM per model with your settings (fp16 or 4-bit), batch size, gradient accumulation, max sequence length, and audio tokens per clip. Does it fit in 16 GB without bf16? If not, what would you change?
5. **Data:** clips per class after the builder runs, total audio hours, augmentation factor, and disk needed for the dataset, the base models (gated on Hugging Face; Andy has access) and checkpoints.
6. **Hyperparameters:** epochs, learning rate, schedule, checkpoint interval, and how resuming works after a spot interruption.
7. **Evaluation:** metrics, how the held-out real recordings (`--test-recordings`) are used, and what counts as good enough.
8. **Deployment:** how the result gets used. Merge the LoRA and convert to GGUF for llama-server? Does llama.cpp support Gemma 4 audio input (`mmproj`) for E2B and E4B, and does a fine-tune keep working through that path? Or does it need transformers at inference time?
9. **Blockers:** anything you need from Andy (data, tokens, decisions), or anything about this setup that blocks you.

A rough total time (setup, data, training, evaluation, export) with a range is fine. I'll check it against the hardware and report to Andy.
