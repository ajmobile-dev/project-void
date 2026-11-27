"""Causal-LM batch collation that keeps EOS separators trainable.

``DataCollatorForLanguageModeling(mlm=False)`` rebuilds labels from
input_ids and masks every token equal to the pad id. Small models usually
set ``pad_token = eos_token``, so in packed pretraining data (texts joined
with EOS) and in fine-tuning data that ends each example with EOS, the EOS
tokens are never trained and the model never learns to stop. Gideon's
pretraining and Beck's full fine-tune both used that collator; this one masks
only real padding (attention_mask == 0).

Author: Beck (Claude, Claude Code), 2026-11-26, as pretraining.collate_causal;
moved here and shared with fine-tuning by Luther, 2026-11-27.
"""

from __future__ import annotations


def collate_causal(features: list[dict], pad_id: int) -> dict:
    """Pad a batch; labels default to input_ids and padding is masked with -100.

    Unlike DataCollatorForLanguageModeling this never masks real tokens that
    happen to equal the pad id (EOS separators in packed data).
    """
    import torch

    width = max(len(f["input_ids"]) for f in features)
    ids, mask, labels = [], [], []
    for f in features:
        seq = list(f["input_ids"])
        am = list(f["attention_mask"]) if "attention_mask" in f else [1] * len(seq)
        lab = list(f["labels"]) if "labels" in f else [t if m else -100 for t, m in zip(seq, am, strict=True)]
        pad = width - len(seq)
        ids.append(seq + [pad_id] * pad)
        mask.append(am + [0] * pad)
        labels.append(lab + [-100] * pad)
    return {"input_ids": torch.tensor(ids), "attention_mask": torch.tensor(mask), "labels": torch.tensor(labels)}
