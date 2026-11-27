"""DatasetService: build, tokenize, inspect, convert and stream training datasets.

This is the replacement for the Pyro5 ``DatasetServer`` in
datasets_extended/start.dataset_server (and its copy in dataset_workspace),
the older ``DatasetServer`` in _make_model/dataset_server, and roughly 60
single-purpose dataset scripts across datasets_extended/, dataset_workspace/,
models/, model_builder/, v0_model_builder/ and _make_model/archived*/.

Legacy method names from start.dataset_server are kept where they make sense
(``column_names``, ``column_names_for``, ``text_column_types``,
``count_tokens``, ``save_batched``) but now return plain data. The old server
returned ``type`` objects, ``IterableDataset`` objects and generators, none
of which Pyro5 can send; its ``save_batched`` had ``remaining=-1`` instead of
``remaining -= 1`` so it never stopped at ``num_batches``; and its daemon
registration sat after ``os._exit(0)``, so it never served at all.

Author: Beck (Claude, Claude Code), 2026-11-26. Hub/catalog packing and the mount/get_batch
batch server (from Gideon's DatasetPipelineUtility) added by Luther, 2026-11-27.
"""

from __future__ import annotations

import json
import os
import pathlib
import time
import urllib.parse

from pegasus.common import BeckService, expose, format_large_number, paths, service_method

from .token_counter import COUNT_KWARGS

CATALOG_FILE = pathlib.Path(__file__).with_name("configs") / "dataset_catalog.json"
REMOVE_COLUMNS = ["dump", "file_path", "int_score", "language", "language_score", "score", "source", "url"]
RENAME_COLUMNS = {"content": "text", "data": "text"}


def load_catalog() -> dict:
    with open(CATALOG_FILE, encoding="utf-8") as fh:
        return json.load(fh)["datasets"]


def _num_proc(requested: int | None) -> int:
    # Fast tokenizers run their own thread pool; turn it off inside worker processes.
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    return max(1, requested or (os.cpu_count() or 1))


def _normalise_columns(ds, keep_extra: bool = False):
    for old, new in RENAME_COLUMNS.items():
        if old in ds.column_names and new not in ds.column_names:
            ds = ds.rename_column(old, new)
    if not keep_extra:
        drop = [c for c in REMOVE_COLUMNS if c in (ds.column_names or [])]
        if drop:
            ds = ds.remove_columns(drop)
    return ds


@expose
class DatasetService(BeckService):
    object_id = "pegasus.datasets"
    legacy_object_ids = ("dataset_server", "dataset-server")
    requirements = ("datasets", "transformers")

    def __init__(self) -> None:
        super().__init__()
        self._streams: dict = {}
        self._mounted: dict = {}

    # ---- catalog and streams (legacy DatasetServer API) ----------------------
    def _stream(self, name: str):
        if name not in self._streams:
            from datasets import load_dataset

            catalog = load_catalog()
            if name not in catalog:
                raise KeyError(f"[unknown_dataset] {name!r}; known: {sorted(catalog)}")
            args = dict(catalog[name]["load"], streaming=True)
            self._streams[name] = _normalise_columns(load_dataset(**args))
        return self._streams[name]

    @service_method
    def catalog(self) -> dict:
        """Known Hub datasets (configs/dataset_catalog.json) and how they load."""
        return load_catalog()

    @service_method
    def column_names(self) -> dict:
        """Column names for every catalog dataset (opens each stream lazily)."""
        return {name: list(self._stream(name).column_names or []) for name in load_catalog()}

    @service_method
    def column_names_for(self, name: str) -> list[str]:
        return list(self._stream(name).column_names or [])

    @service_method
    def text_column_types(self) -> dict:
        """Python type name of the first 'text' value per dataset (was a `type` object)."""
        out = {}
        for name in load_catalog():
            row = next(iter(self._stream(name).take(1)), {})
            out[name] = type(row.get("text")).__name__
        return out

    @service_method
    def sample(self, name: str, n: int = 3, max_chars: int = 500) -> list[dict]:
        """First n rows of a catalog stream, long strings truncated."""
        rows = []
        for row in self._stream(name).take(n):
            rows.append({k: (v[:max_chars] if isinstance(v, str) else v) for k, v in row.items()})
        return rows

    @service_method
    def count_tokens(self, name: str, max_records: int) -> int:
        """Sum the 'token_count' column over the first N rows (fineweb-edu has one)."""
        total = 0
        for row in self._stream(name).take(max_records):
            if "token_count" not in row:
                raise ValueError(f"[missing_column] {name} has no token_count; use TokenCounterService")
            total += int(row["token_count"])
        return total

    @service_method
    def save_batched(self, name: str, batch_size: int, num_batches: int, output_dir: str | None = None) -> list[str]:
        """Save the first num_batches batches of a stream as numbered datasets."""
        from datasets import Dataset

        out = paths.ensure_dir(output_dir or f"datasets/{name.lower()}")
        existing = len([p for p in out.iterdir() if p.is_dir()])
        saved = []
        for i, batch in enumerate(self._stream(name).batch(batch_size=batch_size)):
            if i >= num_batches:
                break
            cols = {"text": batch["text"]}
            if "token_count" in batch:
                cols["token_count"] = batch["token_count"]
            target = out / str(existing + i + 1)
            Dataset.from_dict(cols).save_to_disk(str(target))
            saved.append(str(target))
        return saved

    # ---- building ------------------------------------------------------------
    @service_method
    def build_text_dataset(self, sources: list[str] | str, output_dir: str, tokenizer: str | None = "gpt2",
                           pattern: str = "*.txt", min_chars: int = 1, max_chars: int = 512,
                           num_proc: int | None = None) -> dict:
        """Text files -> dataset with text, char_count, word_count[, token_count].

        One method for preprocess.text-file_dataset, preprocess.text-directory_dataset,
        _books_text_dataset, text_directory_dataset_generator, text_to_arrow,
        openbmb_text_dataset, books_dataset_tokenizer, create_text-corpus_dataset,
        wikipedia_dataset_builder*, text-corpus-dataset.py and friends.
        The default length filter (1..512 characters) is the old ``is_valid``.
        """
        from datasets import load_dataset

        files = _expand(sources, pattern)
        t0 = time.time()
        ds = load_dataset("text", data_files=[str(f) for f in files], split="train")
        ds = ds.map(lambda row: {"text": row["text"].strip()}, num_proc=_num_proc(num_proc))
        ds = ds.filter(lambda row: min_chars <= len(row["text"]) <= max_chars, num_proc=_num_proc(num_proc))
        tok = _load_tokenizer(tokenizer) if tokenizer else None

        def add_counts(batch):
            out = {"char_count": [len(t) for t in batch["text"]],
                   "word_count": [len(t.split()) for t in batch["text"]]}
            if tok is not None:
                out["token_count"] = [len(ids) for ids in tok(batch["text"], **COUNT_KWARGS)["input_ids"]]
            return out

        ds = ds.map(add_counts, batched=True, batch_size=10_000, num_proc=_num_proc(num_proc))
        target = paths.resolve(output_dir)
        if target.exists():
            paths.remove(target)
        ds.save_to_disk(str(target))
        return self._summary(ds, target, t0, files=[str(f) for f in files])

    @service_method
    def build_from_parquet(self, sources: list[str] | str, output_dir: str, text_column: str = "content",
                           pattern: str = "*.parquet", min_chars: int = 1, max_chars: int = 0,
                           num_proc: int | None = None) -> dict:
        """Local parquet files -> normalised text dataset (parquet_dataset, dataset_parquet_reader)."""
        from datasets import load_dataset

        files = _expand(sources, pattern)
        t0 = time.time()
        ds = load_dataset("parquet", data_files=[str(f) for f in files], split="train", num_proc=_num_proc(num_proc))
        if text_column != "text" and text_column in ds.column_names:
            ds = ds.rename_column(text_column, "text")
        ds = _normalise_columns(ds)
        ds = ds.filter(lambda r: len(r["text"].strip()) >= min_chars and (not max_chars or len(r["text"]) <= max_chars),
                       num_proc=_num_proc(num_proc))
        target = paths.resolve(output_dir)
        ds.save_to_disk(str(target))
        return self._summary(ds, target, t0, files=[str(f) for f in files])

    @service_method
    def tokenize_saved(self, input_dir: str, output_dir: str, tokenizer: str = "gpt2", max_length: int = 512,
                       padding: str = "max_length", add_labels: bool = True, batch_size: int = 2_000,
                       num_proc: int | None = None) -> dict:
        """Tokenize a saved text dataset for training (arrow_dataset_tokenizer, core_dataset_tokenizer,
        dataset_tokenizer*, tokenize_text-corpus_dataset, fine-web/wikipedia tokenizers, models/_play).

        padding: 'max_length' (old default), 'longest' or 'none'. With padding,
        labels are -100 on pad positions so padding is not trained on (the old
        scripts copied input_ids, pads included).
        """
        from datasets import load_from_disk

        src = load_from_disk(str(paths.resolve(input_dir, must_exist=True)))
        tok = _load_tokenizer(tokenizer)
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        pad = {"max_length": "max_length", "longest": "longest", "none": False}[padding]
        t0 = time.time()

        def encode(batch):
            enc = tok(batch["text"], truncation=True, max_length=max_length, padding=pad,
                      return_token_type_ids=False)
            if add_labels:
                enc["labels"] = [[t if m else -100 for t, m in zip(ids, mask, strict=True)]
                                 for ids, mask in zip(enc["input_ids"], enc["attention_mask"], strict=True)]
            return enc

        ds = src.map(encode, batched=True, batch_size=batch_size, remove_columns=src.column_names,
                     num_proc=_num_proc(num_proc))
        target = paths.resolve(output_dir)
        ds.save_to_disk(str(target))
        real = sum(sum(m) for m in ds["attention_mask"])
        return {"output_dir": str(target), "rows": len(ds), "columns": ds.column_names, "tokens": int(real),
                "tokens_human": format_large_number(int(real)), "seconds": round(time.time() - t0, 3)}

    @service_method
    def build_packed_dataset(self, source: list[str] | str, output_dir: str, tokenizer: str = "gpt2",
                             block_size: int = 1024, pattern: str = "*.txt", text_column: str = "text",
                             batch_size: int = 2_000, num_proc: int | None = None, max_rows: int = 0) -> dict:
        """Tokenize and pack text into dense block_size sequences for pretraining (no padding).

        source: a dataset saved with save_to_disk (uses text_column), text
        files / a directory of them, or a Hub stream: ``catalog:<name>`` (see
        catalog()) or ``hub:<repo>[:<config>]``, which need ``max_rows`` so a
        call never downloads a whole web corpus by accident (Gideon's
        build_packed_dataset loaded Hub datasets directly). Each text gets an EOS token appended, the
        token stream is concatenated and cut into block_size chunks; the
        leftover tail of each map batch is dropped and reported. Packing idea
        from Gideon's notes; the padded alternative is tokenize_saved.
        """
        from datasets import load_dataset, load_from_disk

        t0 = time.time()
        if isinstance(source, str) and source.startswith(("catalog:", "hub:")):
            ds, text_column = self._take_stream(source, max_rows, text_column), "text"
        else:
            first = paths.resolve(source if isinstance(source, str) else source[0], must_exist=True)
            if isinstance(source, str) and first.is_dir() and (first / "dataset_info.json").exists():
                ds = load_from_disk(str(first))
            else:
                ds = load_dataset("text", data_files=[str(f) for f in _expand(source, pattern)], split="train")
        if text_column != "text":
            ds = ds.rename_column(text_column, "text")
        tok = _load_tokenizer(tokenizer)
        eos = tok.eos_token_id
        if eos is None:
            raise ValueError("[bad_tokenizer] packing needs an eos_token")
        blk = int(block_size)

        def encode(batch):
            texts = [t.strip() for t in batch["text"] if t and t.strip()]
            ids = tok(texts, add_special_tokens=False, return_attention_mask=False)["input_ids"] if texts else []
            return {"input_ids": [seq + [eos] for seq in ids if seq]}

        def pack(batch):
            stream = [t for seq in batch["input_ids"] for t in seq]
            usable = (len(stream) // blk) * blk
            return {"input_ids": [stream[i:i + blk] for i in range(0, usable, blk)]}

        tokenized = ds.map(encode, batched=True, batch_size=batch_size, remove_columns=ds.column_names,
                           num_proc=_num_proc(num_proc))
        total_tokens = int(sum(len(x) for x in tokenized["input_ids"]))
        packed = tokenized.map(pack, batched=True, batch_size=batch_size, remove_columns=tokenized.column_names,
                               num_proc=_num_proc(num_proc))
        dropped = total_tokens - len(packed) * blk
        target = paths.resolve(output_dir)
        packed.save_to_disk(str(target))
        return {"output_dir": str(target), "blocks": len(packed), "block_size": blk, "tokens": total_tokens,
                "packed_tokens": len(packed) * blk, "dropped_tail_tokens": dropped,
                "tokens_human": format_large_number(total_tokens), "seconds": round(time.time() - t0, 3)}

    def _take_stream(self, source: str, max_rows: int, text_column: str):
        """First max_rows texts of a catalog or Hub stream as an in-memory dataset."""
        from datasets import Dataset, load_dataset

        if max_rows <= 0:
            raise ValueError("[bad_argument] Hub and catalog sources need max_rows > 0")
        kind, _, name = source.partition(":")
        if kind == "catalog":
            stream = self._stream(name)
            column = load_catalog()[name].get("text_column", "text")
            column = "text" if column in RENAME_COLUMNS else column
        else:
            repo, _, config = name.partition(":")
            stream = load_dataset(repo, name=config or None, split="train", streaming=True)
            column = text_column
        rows = [{"text": r[column]} for r in stream.take(max_rows) if isinstance(r.get(column), str)]
        if not rows:
            raise ValueError(f"[bad_dataset] no {column!r} text in the first {max_rows} rows of {source}")
        return Dataset.from_list(rows)

    # ---- batch server (Gideon's mount_dataset / get_batch) ------------------
    @service_method(risk="read")
    def mount(self, alias: str, dataset_dir: str) -> dict:
        """Memory-map a saved dataset so clients can stream slices of it with get_batch."""
        from datasets import load_from_disk

        ds = load_from_disk(str(paths.resolve(dataset_dir, must_exist=True)))
        self._mounted[alias] = ds
        return {"alias": alias, "rows": len(ds), "columns": ds.column_names}

    @service_method(risk="read")
    def get_batch(self, alias: str, start: int, batch_size: int = 32, columns: list[str] | None = None) -> dict:
        """Rows [start, start + batch_size) of a mounted dataset as plain lists."""
        if alias not in self._mounted:
            raise KeyError(f"[not_found] dataset alias {alias!r} is not mounted")
        if start < 0 or batch_size <= 0 or batch_size > 10_000:
            raise ValueError("[bad_argument] need start >= 0 and 0 < batch_size <= 10000")
        ds = self._mounted[alias]
        if columns:
            ds = ds.select_columns(columns)
        end = min(len(ds), start + batch_size)
        return {"alias": alias, "start": start, "end": end, "total_rows": len(ds),
                "data": ds[start:end] if end > start else {c: [] for c in ds.column_names}}

    @service_method(risk="read")
    def unmount(self, alias: str) -> bool:
        return self._mounted.pop(alias, None) is not None

    # ---- editing ------------------------------------------------------------
    @service_method
    def add_labels(self, input_dir: str, output_dir: str | None = None) -> dict:
        """labels = input_ids (pads -> -100 when attention_mask exists)."""
        from datasets import load_from_disk

        ds = load_from_disk(str(paths.resolve(input_dir, must_exist=True)))

        def lab(batch):
            masks = batch.get("attention_mask") or [[1] * len(x) for x in batch["input_ids"]]
            return {"labels": [[t if m else -100 for t, m in zip(ids, mk, strict=True)]
                               for ids, mk in zip(batch["input_ids"], masks, strict=True)]}

        return self._save_over(ds.map(lab, batched=True), input_dir, output_dir)

    @service_method
    def remove_columns(self, input_dir: str, columns: list[str], output_dir: str | None = None) -> dict:
        """Drop columns (books_dataset_remove_token_count, dataset_remove_*_column)."""
        from datasets import load_from_disk

        ds = load_from_disk(str(paths.resolve(input_dir, must_exist=True)))
        return self._save_over(ds.remove_columns([c for c in columns if c in ds.column_names]), input_dir, output_dir)

    @service_method
    def rename_column(self, input_dir: str, old: str, new: str, output_dir: str | None = None) -> dict:
        from datasets import load_from_disk

        ds = load_from_disk(str(paths.resolve(input_dir, must_exist=True)))
        return self._save_over(ds.rename_column(old, new), input_dir, output_dir)

    @service_method
    def merge_saved(self, input_dirs: list[str], output_dir: str) -> dict:
        """Concatenate saved datasets with the same columns (datasets_extended/_play, mappedDatasetLoader)."""
        from datasets import concatenate_datasets, load_from_disk

        t0 = time.time()
        parts = [load_from_disk(str(paths.resolve(d, must_exist=True))) for d in input_dirs]
        ds = concatenate_datasets(parts)
        target = paths.resolve(output_dir)
        ds.save_to_disk(str(target))
        return self._summary(ds, target, t0, inputs=len(parts))

    @service_method
    def to_parquet(self, input_dir: str, output_file: str) -> dict:
        """Saved dataset -> one parquet file (arrow2parquet, dataset2parquet, tokenized_pretraining_data)."""
        from datasets import load_from_disk

        ds = load_from_disk(str(paths.resolve(input_dir, must_exist=True)))
        target = paths.resolve(output_file)
        target.parent.mkdir(parents=True, exist_ok=True)
        ds.to_parquet(str(target))
        return {"output_file": str(target), "rows": len(ds), "bytes": target.stat().st_size}

    # ---- inspection ---------------------------------------------------------
    @service_method
    def stats(self, dataset_dir: str) -> dict:
        """Rows, columns, features and token_count total of a saved dataset
        (merge_datasets, saved_dataset_tester, count_dataset_tokens, dataset_explorer*)."""
        from datasets import load_from_disk

        target = paths.resolve(dataset_dir, must_exist=True)
        return self._summary(load_from_disk(str(target)), target, None)

    @service_method
    def head(self, dataset_dir: str, n: int = 3, max_chars: int = 500) -> list[dict]:
        from datasets import load_from_disk

        ds = load_from_disk(str(paths.resolve(dataset_dir, must_exist=True)))
        rows = ds.select(range(min(n, len(ds))))
        return [{k: (v[:max_chars] if isinstance(v, str) else v) for k, v in r.items()} for r in rows]

    # ---- Hub parquet --------------------------------------------------------
    @service_method
    def list_parquet_urls(self, repo_id: str, split: str | None = None) -> list[dict]:
        """Parquet shards of a Hub dataset from datasets-server (download_parquet-files)."""
        from pegasus.utilities.web_utils import safe_get

        token = os.environ.get("HF_TOKEN")
        resp = safe_get(f"https://datasets-server.huggingface.co/parquet?dataset={urllib.parse.quote(repo_id)}",
                        timeout=60, headers={"Authorization": f"Bearer {token}"} if token else {})
        files = resp.json().get("parquet_files", [])
        return [{"url": f["url"], "size": f.get("size"), "config": f.get("config"), "split": f.get("split")}
                for f in files if split is None or f.get("split") == split]

    @service_method
    def download_parquet(self, repo_id: str, output_dir: str, split: str | None = None, max_files: int = 0) -> dict:
        """Download parquet shards directly (the old script wrote a curl shell script instead)."""
        from pegasus.utilities.web_utils import safe_get

        shards = self.list_parquet_urls(repo_id, split)
        if max_files:
            shards = shards[:max_files]
        out = paths.ensure_dir(output_dir)
        saved = []
        for i, shard in enumerate(shards):
            target = out / f"{shard.get('config') or 'default'}-{shard.get('split') or 'all'}-{i:05d}.parquet"
            if target.exists() and shard.get("size") and target.stat().st_size == shard["size"]:
                saved.append(str(target))
                continue
            with safe_get(shard["url"], stream=True, timeout=600) as resp:
                with open(target, "wb") as fh:
                    for chunk in resp.iter_content(1 << 20):
                        fh.write(chunk)
            saved.append(str(target))
        return {"repo_id": repo_id, "files": saved}

    # ---- helpers ------------------------------------------------------------
    @staticmethod
    def _summary(ds, target, t0, **extra) -> dict:
        out = {"path": str(target), "rows": len(ds), "columns": ds.column_names,
               "features": {k: str(v) for k, v in ds.features.items()}}
        if "token_count" in ds.column_names:
            total = int(sum(ds.with_format("numpy")["token_count"]))
            out.update(tokens=total, tokens_human=format_large_number(total))
        if t0 is not None:
            out["seconds"] = round(time.time() - t0, 3)
        out.update(extra)
        return out

    def _save_over(self, ds, input_dir: str, output_dir: str | None) -> dict:
        """Save to output_dir, or atomically replace input_dir when output_dir is None."""
        src = paths.resolve(input_dir)
        if output_dir:
            target = paths.resolve(output_dir)
            ds.save_to_disk(str(target))
            return self._summary(ds, target, None)
        tmp = src.with_name(src.name + ".tmp-beck")
        ds.save_to_disk(str(tmp))
        backup = src.with_name(src.name + ".old-beck")
        src.rename(backup)
        tmp.rename(src)
        paths.remove(backup)
        from datasets import load_from_disk

        return self._summary(load_from_disk(str(src)), src, None)


def _load_tokenizer(name: str):
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(paths.model_ref(name))


def _expand(sources, pattern: str):
    items = [sources] if isinstance(sources, str) else list(sources)
    files = []
    for item in items:
        p = paths.resolve(item, must_exist=True)
        files.extend(sorted(p.glob(pattern)) if p.is_dir() else [p])
    files = [f for f in files if f.is_file() and not f.name.startswith(".")]
    if not files:
        raise FileNotFoundError(f"[not_found] no files matching {pattern}")
    return files
