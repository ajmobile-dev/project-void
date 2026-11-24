"""
Shared code for the Gemma 4 speaker-recognition fine-tune:
bin/train_voice_lora.py and bin/eval_voice_model.py.

Reads the dataset written by bin/build_voice_dataset.py:
    <dataset>/{train,val,test}.jsonl   rows with "audio", "label", "messages"
    <dataset>/audio/<split>/*.wav      mono 16 kHz PCM_16

Paths: every path is an argument. Relative defaults resolve against DATA_DIR
(environment variable, default: current directory), so nothing assumes /python.
"""

import json
import os
from pathlib import Path

import numpy as np
import soundfile as sf

DEFAULT_BASE_MODEL = "google/gemma-4-e2b-it"
SR = 16000
# The audio encoder (Gemma4AudioModel) doesn't support SDPA; the text decoder does. Vision is unused, so eager.
ATTN_IMPLEMENTATION = {"": "sdpa", "text_config": "sdpa", "audio_config": "eager", "vision_config": "eager"}
# Keys Gemma4ForConditionalGeneration.forward accepts that the processor produces.
MODEL_INPUT_KEYS = ("input_ids", "attention_mask", "input_features", "input_features_mask", "mm_token_type_ids")


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", ".")).expanduser()


def resolve(p) -> Path:
    p = Path(p).expanduser()
    return p if p.is_absolute() else data_dir() / p


def load_rows(dataset: Path, split: str) -> list[dict]:
    path = dataset / f"{split}.jsonl"
    if not path.exists():
        raise SystemExit(f"{path} not found. Build the dataset first with bin/build_voice_dataset.py.")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for r in rows:
        r["audio_path"] = str(dataset / r["audio"])
    return rows


def load_audio(path: str) -> np.ndarray:
    audio, sr = sf.read(path, dtype="float32", always_2d=True)
    if sr != SR:
        raise ValueError(f"{path}: {sr} Hz, expected {SR}. Rebuild with bin/build_voice_dataset.py.")
    return audio.mean(axis=1)


def _strip_audio_refs(messages: list[dict]) -> list[dict]:
    """The processor gets the waveform separately; the chat template only needs the audio slot."""
    out = []
    for m in messages:
        content = m["content"]
        if isinstance(content, list):
            content = [{"type": "audio"} if c.get("type") == "audio" else c for c in content]
        out.append({**m, "content": content})
    return out


def prompt_and_full_text(processor, row: dict) -> tuple[str, str]:
    """Return (prompt ending with the model-turn header, prompt + answer + end of turn)."""
    messages = _strip_audio_refs(row["messages"])
    user_only = [m for m in messages if m["role"] != "assistant"]
    prompt = processor.apply_chat_template(user_only, tokenize=False, add_generation_prompt=True)
    full = processor.apply_chat_template(messages, tokenize=False)
    if not full.startswith(prompt):
        # The template renders the generation header differently from a finished turn. Build it by
        # hand, keeping whatever end-of-turn marker the template puts after the answer.
        label = row["label"]
        after = full[full.rfind(label) + len(label):] if label in full else ""
        full = prompt + label + after.split("\n")[0]
    return prompt, full


class VoiceCollator:
    """Tokenizes prompt + answer with the audio, and masks the loss to the answer tokens only."""

    def __init__(self, processor):
        self.processor = processor
        self.processor.tokenizer.padding_side = "right"

    def __call__(self, rows: list[dict]) -> dict:
        import torch

        audios = [load_audio(r["audio_path"]) for r in rows]
        prompts, fulls = zip(*(prompt_and_full_text(self.processor, r) for r in rows))
        enc = self.processor(text=list(fulls), audio=audios, return_tensors="pt", padding=True)
        prompt_enc = self.processor(text=list(prompts), audio=audios, return_tensors="pt", padding=True)
        prompt_lens = prompt_enc["attention_mask"].sum(dim=1)

        labels = enc["input_ids"].clone()
        labels[enc["attention_mask"] == 0] = -100
        for i, n in enumerate(prompt_lens.tolist()):
            labels[i, :n] = -100
        if (labels != -100).sum(dim=1).min() == 0:
            raise ValueError("A row has no answer tokens left after masking; check the chat template.")

        batch = {k: v for k, v in enc.items() if k in MODEL_INPUT_KEYS}
        batch["labels"] = labels
        return batch


def label_names(rows: list[dict]) -> list[str]:
    return sorted({r["label"] for r in rows})


def make_fp16_safe(model) -> int:
    """Gemma 4's audio encoder masks padded frames with attention_invalid_logits_value = -1e9, which
    overflows fp16 ("value cannot be converted to type c10::Half"). Its attention logits are soft-capped
    to +/- attention_logit_cap (50) first, so -1e4 still gives masked positions zero weight after softmax.
    Returns the number of config objects changed."""
    changed, seen = 0, set()
    for module in model.modules():
        cfg = getattr(module, "config", None)
        if cfg is None or id(cfg) in seen:
            continue
        seen.add(id(cfg))
        for c in [cfg] + [getattr(cfg, k, None) for k in ("audio_config", "vision_config", "text_config")]:
            v = getattr(c, "attention_invalid_logits_value", None) if c is not None else None
            if v is not None and v < -6.0e4:
                c.attention_invalid_logits_value = -1.0e4
                changed += 1
    return changed
