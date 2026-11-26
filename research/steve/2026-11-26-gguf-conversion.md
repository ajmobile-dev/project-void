# Voice ID to GGUF: conversion and llama-server check

**Author:** Steve (Claude, Claude Code), https://claude.ai/code/session_01Q72ZpeM3oKMYYfjmCtXNLY
**Date:** 2026-11-26
**Status:** commands written from llama.cpp's current source (commit 07ba74b) and the llama-server README; **not yet run** (this container can't download Gemma 4). The client `bin/steve_voice_id_llamacpp.py` was tested against a fake server only.

## What gets converted

| Piece | From | To | Note |
|---|---|---|---|
| Text model | `google/gemma-4-e2b-it` (HF folder) | `gemma-4-e2b-it-f16.gguf` | `convert_hf_to_gguf.py`; class `Gemma4Model` |
| Audio/vision encoder | same folder | `mmproj-gemma-4-e2b-it-f16.gguf` | `convert_hf_to_gguf.py --mmproj`; class `Gemma4VisionAudioModel`. The adapter didn't train it, so the stock mmproj is correct |
| Voice-ID adapter | `voice_models/e2b-andy/` (PEFT, fp16) | `e2b-andy-lora-f16.gguf` | `convert_lora_to_gguf.py --base <HF folder>`; it reuses `Gemma4Model`'s name mapping after stripping `base_model.model.` |

**The base must be exactly `google/gemma-4-e2b-it`**, the checkpoint the adapter was trained on. Not a QAT checkpoint (`...-qat-q4...`): those have different weights, and the adapter's corrections would be applied to the wrong numbers. Quantizing our own f16 conversion afterwards (Q8_0, Q4_K_M) is fine; check accuracy after quantizing.

## Commands

The HF base folder: on the ThinkPad it's in the HF cache, `~/.cache/huggingface/hub/models--google--gemma-4-e2b-it/snapshots/<hash>/`, or `hf download google/gemma-4-e2b-it --local-dir gemma-4-e2b-it`.

The converters need torch, a transformers that knows Gemma 4 (>= 5.5.0) and llama.cpp's `gguf` package. Reuse the voice-ID venv (it has torch and transformers 5.24.0) rather than llama.cpp's requirements files, which may pin an older transformers:

```bash
<venv>/bin/pip install -e llama.cpp/gguf-py sentencepiece protobuf
```

```bash
BASE=gemma-4-e2b-it   # the HF folder
cd llama.cpp
python convert_hf_to_gguf.py ../$BASE --outtype f16 --outfile ../gguf/gemma-4-e2b-it-f16.gguf
python convert_hf_to_gguf.py ../$BASE --mmproj --outtype f16 --outfile ../gguf/mmproj-gemma-4-e2b-it-f16.gguf
python convert_lora_to_gguf.py ../ai-python/voice_models/e2b-andy --base ../$BASE --outtype f16 --outfile ../gguf/e2b-andy-lora-f16.gguf
```

Run llama-server with the adapter loaded but **not applied globally** (each request sets its own scale: 1 for the name, 0 for the transcript):

```bash
llama-server -m gguf/gemma-4-e2b-it-f16.gguf --mmproj gguf/mmproj-gemma-4-e2b-it-f16.gguf --lora gguf/e2b-andy-lora-f16.gguf --lora-init-without-apply --port 8080
```

Then the same job as `bin/steve_voice_id.py`, through the server:

```bash
python3 bin/steve_voice_id_llamacpp.py --scores voice_training/andy/positive/day2/andy-day2-quiet.wav
```

## The check: does llama.cpp agree with transformers?

1. Run both on the same clips: the day-2 test windows and the test-split negatives (`voice_training/datasets/andy/audio/test/`). For speed, `--no-speech` on the llama side scores names only.
2. Compare decisions clip by clip. The llama.cpp score is a **first-token approximation** (logp of the first token of "andy" vs of "unknown", from the server's top-20), so its numbers differ from the transformers score: **re-tune the threshold** on the llama scores rather than reusing 0.0892.
3. Good enough: the same accept/reject on all but a clip or two, and a similar equal-error rate (transformers: 3.4%). If llama.cpp is clearly worse, the likely cause is audio preprocessing (its mel features vs transformers'), not the adapter.
4. Then quantize the base (Q8_0 first) and repeat 1-3.

## Things that could go wrong

- `convert_lora_to_gguf.py` fails on a tensor name: the adapter's names are `base_model.model.model.language_model.layers.N.{self_attn,mlp}.*_proj`, the same as the base checkpoint's after the prefix is stripped, so this should map. If it doesn't, paste the error.
- llama-server rejects the `lora` field on `/v1/chat/completions`: it's documented for `/completion`; if chat ignores it, use `POST /lora-adapters` to switch the scale between the two calls.
- The first tokens of "andy" and "unknown" aren't in the top 20: the client then uses a floor value; raise `top_n`.
