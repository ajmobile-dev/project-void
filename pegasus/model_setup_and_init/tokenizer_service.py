"""TokenizerService: train, retrain, inspect and serve tokenizers.

Consolidates the tokenizer builders: models/mk_new_tokenizer,
models_v0/{mk_new_tokenizer, mk_oem_tokenizer}, models/_new_model (BPE part),
models/testrun_new_tokenizer, latest.models-backup/{create_new_tokenizer,
create_new_tokenizer_not_working, _new_llama3_500K_model*,
new_slow_bpe_tokenizer.py}, model_builder/create_new_tokenizer,
v0_model_builder/create_new_tokenizer, models_/create_new_tokenizer,
oem_model_trainer/create_new_tokenizer, _make_model/new_tokenizer.py and
_make_model/archived*/_1_tokenizer_builder*.py / _tokenizer.py, plus the
Pyro5 StandaloneTokenizer in _make_model/tokenizer_server.

Two explicit modes replace the old scripts' mix:

* ``train_bpe``: a new byte-level BPE from scratch (tokenizers library),
  optionally copying special tokens and the chat template from a base model.
* ``retrain_from``: ``train_new_from_iterator`` on an existing fast tokenizer
  (keeps its pre-tokenizer, normalizer and special tokens; new vocabulary).

Fixed on the way:

* mk_new_tokenizer trained a custom BPE and then threw it away by reloading
  the OEM tokenizer, so the result was always the retrain path.
* Its normalizer chained NFKC, NFC, NFKD and NFD, which undo each other.
* ``get_text_token_count`` returned ``len(BatchEncoding)``: the number of keys
  (2 or 3), not the number of tokens.
* The DEFAULT_TOKENIZER symlink is only replaced when asked (``link_as``).

Author: Beck (Claude, Claude Code), 2026-11-26. Vocabulary alignment, OEM staging and the
chars-per-token (fertility) figure added from Gideon's tokenizer factory by Luther, 2026-11-27.
"""

from __future__ import annotations

import pathlib
import threading
from typing import Iterator

from pegasus.common import BeckService, expose, paths, service_method

#: Gideon's OEM tokenizer shortcuts (stage_oem_tokenizer); any Hub id or local path also works.
OEM_TOKENIZERS = {"llama-3.2": "meta-llama/Llama-3.2-1B", "gpt2": "openai-community/gpt2",
                  "bloom": "bigscience/bloom-1b7", "gemma": "google/gemma-2-2b"}


def align_vocab(vocab_size: int, multiple: int = 64) -> int:
    """Round a vocabulary size up to a multiple (64 keeps embedding matmuls Tensor-Core friendly; Gideon)."""
    if multiple <= 1:
        return int(vocab_size)
    return ((int(vocab_size) + multiple - 1) // multiple) * multiple


LEGACY_SPECIAL_TOKENS = {"unk_token": "_u.", "cls_token": "_c.", "sep_token": "_s.", "bos_token": "_b.",
                         "eos_token": "_e.", "pad_token": "_p.", "mask_token": "_m."}


def iter_corpus(files: list[pathlib.Path], max_lines: int = 0) -> Iterator[str]:
    n = 0
    for f in files:
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                text = line.strip()
                if not text:
                    continue
                yield text
                n += 1
                if max_lines and n >= max_lines:
                    return


def _corpus_files(corpus: list[str] | str, pattern: str = "*.txt") -> list[pathlib.Path]:
    items = [corpus] if isinstance(corpus, str) else corpus
    out = []
    for item in items:
        p = paths.resolve(item, must_exist=True)
        out.extend(sorted(p.glob(pattern)) if p.is_dir() else [p])
    if not out:
        raise FileNotFoundError("[not_found] corpus has no files")
    return out


@expose
class TokenizerService(BeckService):
    object_id = "pegasus.tokenizer"
    requirements = ("tokenizers", "transformers")
    legacy_object_ids = ("standalone-tokenizer",)

    def __init__(self, default_tokenizer: str = "gpt2") -> None:
        super().__init__()
        self._default = default_tokenizer
        self._loaded: dict = {}
        self._lock = threading.Lock()

    def _load(self, name: str | None):
        name = name or self._default
        with self._lock:
            if name not in self._loaded:
                from transformers import AutoTokenizer

                self._loaded[name] = AutoTokenizer.from_pretrained(paths.model_ref(name))
            return self._loaded[name]

    # ---- legacy StandaloneTokenizer API (port 5433, "standalone-tokenizer") ----
    @service_method
    def tokenize(self, text: str | list[str], tokenizer: str | None = None) -> dict:
        """input_ids and attention_mask for a string or list of strings (no padding)."""
        enc = self._load(tokenizer)(text)
        return {"input_ids": enc["input_ids"], "attention_mask": enc["attention_mask"]}

    @service_method
    def decode(self, input_ids: list[int], tokenizer: str | None = None, skip_special_tokens: bool = True) -> str:
        return self._load(tokenizer).decode(input_ids, skip_special_tokens=skip_special_tokens)

    @service_method
    def inspect(self, tokenizer: str | None = None, sample: str = "Process finished with exit code") -> dict:
        """Vocabulary size, special tokens and a round-trip of a sample string."""
        tok = self._load(tokenizer)
        ids = tok.encode(sample, add_special_tokens=False)
        return {
            "tokenizer": tokenizer or self._default,
            "class": type(tok).__name__,
            "vocab_size": tok.vocab_size,
            "len": len(tok),
            "special_tokens": tok.special_tokens_map,
            "has_chat_template": bool(getattr(tok, "chat_template", None)),
            "sample": sample,
            "sample_ids": ids,
            "sample_token_count": len(ids),
            "chars_per_token": round(len(sample) / max(len(ids), 1), 3),
            "round_trip": tok.decode(ids),
        }

    # ---- building ----------------------------------------------------------
    @service_method
    def train_bpe(self, corpus: list[str] | str, output_dir: str, vocab_size: int = 32_000,
                  base_tokenizer: str | None = None, lowercase: bool = False, strip_accents: bool = False,
                  max_lines: int = 0, min_frequency: int = 2, link_as: str | None = None,
                  vocab_multiple: int = 64) -> dict:
        """Train a new byte-level BPE tokenizer from text files and save it.

        Special tokens and the chat template come from ``base_tokenizer`` when
        given (the old scripts used repos()[0], a Llama model); otherwise the
        legacy "_b." / "_e." style tokens are used.
        """
        from tokenizers import Tokenizer, decoders, models, normalizers, pre_tokenizers, trainers
        from transformers import AutoTokenizer, PreTrainedTokenizerFast

        files = _corpus_files(corpus)
        special_map, chat_template = dict(LEGACY_SPECIAL_TOKENS), None
        if base_tokenizer:
            base = AutoTokenizer.from_pretrained(base_tokenizer)
            special_map = {k: v for k, v in base.special_tokens_map.items() if isinstance(v, str)}
            chat_template = getattr(base, "chat_template", None)
        specials = list(dict.fromkeys(special_map.values()))

        tok = Tokenizer(models.BPE(byte_fallback=True))
        norm = [normalizers.NFKC()]
        if strip_accents:
            norm += [normalizers.NFD(), normalizers.StripAccents(), normalizers.NFC()]
        if lowercase:
            norm.append(normalizers.Lowercase())
        tok.normalizer = normalizers.Sequence(norm)
        tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
        tok.decoder = decoders.ByteLevel()
        trainer = trainers.BpeTrainer(vocab_size=align_vocab(vocab_size, vocab_multiple), min_frequency=min_frequency,
                                      special_tokens=specials,
                                      initial_alphabet=pre_tokenizers.ByteLevel.alphabet())
        tok.train_from_iterator(iter_corpus(files, max_lines), trainer=trainer)

        fast = PreTrainedTokenizerFast(tokenizer_object=tok, **special_map)
        if chat_template:
            fast.chat_template = chat_template
        out = paths.ensure_dir(output_dir)
        fast.save_pretrained(str(out))
        result = {"output_dir": str(out), "vocab_size": fast.vocab_size, "files": [str(f) for f in files],
                  "special_tokens": special_map}
        if link_as:
            result["link"] = self._link(out, link_as)
        return result

    @service_method
    def train_wordpiece(self, corpus: list[str] | str, output_dir: str, vocab_size: int = 32_000,
                        lowercase: bool = True, max_lines: int = 0, min_frequency: int = 2) -> dict:
        """Train a BERT-style WordPiece tokenizer ([CLS] $A [SEP] template) from text files.

        From ai-development custom_libs/_setup.py createWordPieceTokenizer. Its BPE
        sibling closed sequences with the CLS token instead of SEP; that bug is
        not carried over (train_bpe has no post-processor template).
        """
        from tokenizers import Tokenizer, decoders, models, normalizers, pre_tokenizers, processors, trainers
        from transformers import PreTrainedTokenizerFast

        files = _corpus_files(corpus)
        special = {"unk_token": "[UNK]", "cls_token": "[CLS]", "sep_token": "[SEP]", "pad_token": "[PAD]",
                   "mask_token": "[MASK]"}
        tok = Tokenizer(models.WordPiece(unk_token="[UNK]"))
        tok.normalizer = normalizers.Sequence([normalizers.NFKC()] + ([normalizers.Lowercase()] if lowercase else []))
        tok.pre_tokenizer = pre_tokenizers.Whitespace()
        tok.decoder = decoders.WordPiece(prefix="##")
        tok.train_from_iterator(iter_corpus(files, max_lines), trainer=trainers.WordPieceTrainer(
            vocab_size=vocab_size, min_frequency=min_frequency, special_tokens=list(special.values())))
        cls_id, sep_id = tok.token_to_id("[CLS]"), tok.token_to_id("[SEP]")
        tok.post_processor = processors.TemplateProcessing(
            single="[CLS] $A [SEP]", pair="[CLS] $A [SEP] $B:1 [SEP]:1",
            special_tokens=[("[CLS]", cls_id), ("[SEP]", sep_id)])
        fast = PreTrainedTokenizerFast(tokenizer_object=tok, **special)
        out = paths.ensure_dir(output_dir)
        fast.save_pretrained(str(out))
        return {"output_dir": str(out), "vocab_size": fast.vocab_size, "files": [str(f) for f in files],
                "special_tokens": special}

    @service_method
    def retrain_from(self, base_tokenizer: str, corpus: list[str] | str, output_dir: str,
                     vocab_size: int = 32_000, max_lines: int = 0, link_as: str | None = None) -> dict:
        """New vocabulary for an existing fast tokenizer (train_new_from_iterator)."""
        from transformers import AutoTokenizer

        files = _corpus_files(corpus)
        base = AutoTokenizer.from_pretrained(base_tokenizer)
        new = base.train_new_from_iterator(iter_corpus(files, max_lines), vocab_size=vocab_size)
        out = paths.ensure_dir(output_dir)
        new.save_pretrained(str(out))
        result = {"output_dir": str(out), "base": base_tokenizer, "vocab_size": new.vocab_size,
                  "files": [str(f) for f in files]}
        if link_as:
            result["link"] = self._link(out, link_as)
        return result

    @service_method(risk="write")
    def stage_oem_tokenizer(self, name: str, output_dir: str) -> dict:
        """Copy an existing model's tokenizer (llama-3.2, gpt2, bloom, gemma or any Hub id) into the data root.

        Sets pad_token to eos_token when the tokenizer has none (Gideon's stage_oem_tokenizer).
        """
        from transformers import AutoTokenizer

        ref = OEM_TOKENIZERS.get(name, name)
        tok = AutoTokenizer.from_pretrained(paths.model_ref(ref))
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        out = paths.ensure_dir(output_dir)
        tok.save_pretrained(str(out))
        return {"source": ref, "output_dir": str(out), "vocab_size": len(tok), "pad_token_id": tok.pad_token_id,
                "bos_token_id": tok.bos_token_id, "eos_token_id": tok.eos_token_id}

    @staticmethod
    def _link(target: pathlib.Path, link_as: str) -> str:
        link = paths.resolve(link_as)
        if link.is_symlink() or link.is_file():
            link.unlink()
        elif link.exists():
            raise FileExistsError(f"[link_exists] {link} is a directory, not a link")
        link.symlink_to(target, target_is_directory=True)
        return str(link)
