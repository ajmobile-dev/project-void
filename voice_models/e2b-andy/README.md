# Voice-ID adapter: e2b-andy

- **Base model:** `google/gemma-4-e2b-it` (not included; download from Hugging Face)
- **Method:** LoRA r=16, alpha=32, text decoder only; fp16 base during training
- **Weights:** fp16, 410 tensors
- **Trained by:** bin/train_voice_lora.py, run `voice_runs/e2b`, 150 steps, 4.8 min, peak 10.47 GB

## Prompt (must match at inference)

User turn: the audio clip, then the text
`Who is speaking in this audio? Answer with the speaker's name, or "unknown" if you don't recognize them.`
The model answers with a name or `unknown`. Score = logp(name) - logp(unknown); accept when above the threshold.

## Results

- `metrics-test-reverb-noise` at_threshold: threshold 0.0, false accepts 8/174, false rejects 1/58
- `metrics-test-reverb-noise` equal_error_on_this_split: threshold 2.2811, false accepts 8/174, false rejects 3/58
- `metrics-test` at_threshold: threshold 0.0892, false accepts 1/174, false rejects 6/58
- `metrics-test` equal_error_on_this_split: threshold -7.6095, false accepts 6/174, false rejects 2/58
