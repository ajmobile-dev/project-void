"""TokenCounterService: one correct token counter instead of about 25 variants.

Replaces, among others: models/text_dataset_token_counter,
models/text_file_dataset_token_counter, models/count_dataset_tokens,
dataset_workspace/{text_files_token_counter, tokenized_token_counter,
tokenized_dataset_tester, file_dataset}, datasets_extended/
{count_streaming_dataset_tokens, fineweb_edu_dataset, parquet_dataset,
merge_datasets, saved_dataset_tester}, model_builder/{dataset_token_counter,
tokenized_dataset_token_counter}, _make_model/** counters, and the counting
helpers in _functions.py.

Bugs fixed (all of them changed the reported totals):

1. ``count_tokenized_dataset_tokens`` summed the token *ids* (``sum(input_ids)``)
   instead of counting them.
2. ``countTokens`` padded every text to 512 and then called ``len()`` on ints.
3. Counters that tokenized with ``padding="max_length"`` or ``padding=True``
   counted pad tokens (text_directory_dataset_generator, text_to_arrow,
   preprocess.* non-batched path). Counting here never pads or truncates.
4. Tokenized datasets saved with padding were counted with ``len(input_ids)``;
   here ``attention_mask`` is used when present, so pads are excluded.
5. count_streaming_dataset_tokens re-streamed from the start for every batch
   (``skip(start)``), and overwrote its kwargs dict with an int after the
   first batch; fineweb_edu_dataset used a dict as an int.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import itertools
import threading
import time
from typing import Callable, Iterable

from pegasus.common import BeckService, expose, format_large_number, paths, service_method

COUNT_KWARGS = {"add_special_tokens": False, "truncation": False, "padding": False,
                "return_attention_mask": False, "return_token_type_ids": False}


def count_texts(tokenizer, texts: Iterable[str], add_special_tokens: bool = False,
                batch_size: int = 1_000, strip: bool = True) -> dict:
    """Count tokens, characters, words and non-empty rows for an iterable of strings."""
    kwargs = dict(COUNT_KWARGS, add_special_tokens=add_special_tokens)
    tokens = chars = words = rows = 0
    it = iter(texts)
    while True:
        batch = list(itertools.islice(it, batch_size))
        if not batch:
            break
        if strip:
            batch = [t.strip() for t in batch]
        batch = [t for t in batch if t]
        if not batch:
            continue
        enc = tokenizer(batch, **kwargs)
        tokens += sum(len(ids) for ids in enc["input_ids"])
        chars += sum(len(t) for t in batch)
        words += sum(len(t.split()) for t in batch)
        rows += len(batch)
    return {"rows": rows, "tokens": tokens, "characters": chars, "words": words,
            "tokens_human": format_large_number(tokens)}


def count_tokenized_rows(rows: Iterable[dict]) -> dict:
    """Count real tokens in already-tokenized rows (attention_mask aware)."""
    tokens = padded = n = 0
    for row in rows:
        ids = row["input_ids"]
        mask = row.get("attention_mask")
        real = int(sum(mask)) if mask is not None else len(ids)
        tokens += real
        padded += len(ids) - real
        n += 1
    return {"rows": n, "tokens": tokens, "pad_tokens": padded, "tokens_human": format_large_number(tokens)}


def estimate_pretraining(num_parameters: int, num_tokens: int, flops_per_second: float) -> dict:
    """~6 FLOPs per parameter per token (generic_stuff/generic_utils.py)."""
    total = 6.0 * num_parameters * num_tokens
    seconds = total / flops_per_second
    return {"total_flops": total, "seconds": seconds, "hours": seconds / 3600, "days": seconds / 86400}


@expose
class TokenCounterService(BeckService):
    object_id = "pegasus.token_counter"

    def __init__(self, tokenizer_loader: Callable[[str], object] | None = None) -> None:
        super().__init__()
        self._loader = tokenizer_loader or self._default_loader
        self._tokenizers: dict = {}
        self._lock = threading.Lock()

    @staticmethod
    def _default_loader(name: str):
        from transformers import AutoTokenizer

        return AutoTokenizer.from_pretrained(paths.model_ref(name))

    def tokenizer(self, name: str):
        with self._lock:
            if name not in self._tokenizers:
                self._tokenizers[name] = self._loader(name)
            return self._tokenizers[name]

    @service_method
    def count_text(self, text: str, tokenizer: str = "gpt2", add_special_tokens: bool = False) -> int:
        """Tokens in one string."""
        return count_texts(self.tokenizer(tokenizer), [text], add_special_tokens, strip=False)["tokens"]

    @service_method
    def count_texts(self, texts: list[str], tokenizer: str = "gpt2", add_special_tokens: bool = False) -> dict:
        """Totals for a list of strings (empty strings are skipped)."""
        return count_texts(self.tokenizer(tokenizer), texts, add_special_tokens)

    @service_method
    def count_text_files(self, paths_or_dir: list[str] | str, tokenizer: str = "gpt2",
                         pattern: str = "*.txt", add_special_tokens: bool = False) -> dict:
        """Line-by-line token totals for text files (or every match in a directory)."""
        files = _expand(paths_or_dir, pattern)
        tok = self.tokenizer(tokenizer)
        per_file, t0 = [], time.time()
        for f in files:
            with open(f, encoding="utf-8", errors="replace") as fh:
                stats = count_texts(tok, fh, add_special_tokens)
            per_file.append({"path": str(f), **stats})
        total = sum(p["tokens"] for p in per_file)
        return {"files": per_file, "tokens": total, "tokens_human": format_large_number(total),
                "seconds": round(time.time() - t0, 3)}

    @service_method
    def count_saved_dataset(self, dataset_dir: str, column: str = "token_count") -> dict:
        """Sum a token-count column of a dataset saved with save_to_disk."""
        from datasets import load_from_disk

        ds = load_from_disk(str(paths.resolve(dataset_dir, must_exist=True)))
        if column not in ds.column_names:
            raise ValueError(f"[missing_column] {column!r} not in {ds.column_names}")
        total = int(sum(ds.with_format("numpy")[column]))
        return {"rows": len(ds), "tokens": total, "tokens_human": format_large_number(total)}

    @service_method
    def count_tokenized_dataset(self, dataset_dir: str, batch_size: int = 100_000) -> dict:
        """Real (non-pad) tokens in a tokenized dataset saved with save_to_disk."""
        from datasets import load_from_disk

        ds = load_from_disk(str(paths.resolve(dataset_dir, must_exist=True)))
        cols = [c for c in ("input_ids", "attention_mask") if c in ds.column_names]
        totals = {"rows": 0, "tokens": 0, "pad_tokens": 0}
        for start in range(0, len(ds), batch_size):
            batch = ds.select_columns(cols)[start:start + batch_size]
            rows = ({k: batch[k][i] for k in cols} for i in range(len(batch["input_ids"])))
            part = count_tokenized_rows(rows)
            for k in totals:
                totals[k] += part[k]
        totals["tokens_human"] = format_large_number(totals["tokens"])
        return totals

    @service_method
    def count_streaming(self, path: str, split: str = "train", name: str | None = None,
                        text_column: str = "text", max_records: int = 10_000, tokenizer: str = "gpt2",
                        add_special_tokens: bool = False) -> dict:
        """Count tokens in the first N records of a streamed Hub dataset, in one pass."""
        from datasets import load_dataset

        stream = load_dataset(path, name=name, split=split, streaming=True)
        texts = (row[text_column] for row in itertools.islice(stream, max_records))
        stats = count_texts(self.tokenizer(tokenizer), texts, add_special_tokens)
        stats.update({"dataset": path, "split": split, "max_records": max_records})
        return stats

    @service_method
    def estimate_pretraining_time(self, num_parameters: int, num_tokens: int,
                                  flops_per_second: float = 1e10) -> dict:
        """Rough compute estimate: 6 * parameters * tokens / FLOP/s."""
        return estimate_pretraining(num_parameters, num_tokens, flops_per_second)


def _expand(paths_or_dir, pattern: str):
    items = [paths_or_dir] if isinstance(paths_or_dir, str) else list(paths_or_dir)
    files = []
    for item in items:
        p = paths.resolve(item, must_exist=True)
        files.extend(sorted(p.glob(pattern)) if p.is_dir() else [p])
    return [f for f in files if f.is_file() and not f.name.startswith(".")]
