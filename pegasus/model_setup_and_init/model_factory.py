"""ModelFactory: create, size, download and smoke-test causal language models.

Consolidates models/model_utils.py (plus its copies in v0_model_builder,
latest.models-backup, models_, archived/models, _make_model/_3_model.py and
_make_model/archived*/_model.py / _3_model.py), models/mk_model,
models_v0/mk_model, models/_new_model, the create_new_model scripts in every
model_builder lineage, _make_model/archived/_config_generator.py (parameter
count grid), models/download_model, and the smoke-test generate block that
was copied into almost every script (oem_model_trainer/main, testing_driver).

Fixed on the way:

* ``buildConfigArgs`` set ``vocab_size=0`` (a model with no embeddings) and a
  ``model_max_length`` key that model configs do not use.
* ``buildModel_FromDict`` called the keyword builders and ignored the
  ``*_FromDict`` functions it was named after.
* Model sizes and the output directory are explicit arguments instead of the
  ``model.dir.path`` pointer file that train_new_model read back.
* The init_empty_weights -> to_empty -> init_weights recipe left the weights
  and the rotary-embedding buffers as uninitialised memory (on transformers 5,
  weight std ~1e24 and NaN loss). Gideon's notes flagged the buffer problem;
  Beck reproduced it and fixed it: models are now built with a normal
  ``from_config`` and checked so that a fresh model's loss is close to ln(V).

Andy's size catalog: configs/llm_configs.json is Andy's sweep of 1,920
(hidden_size, num_hidden_layers, num_attention_heads) combinations with their
parameter counts, generated with PostgreSQL. ``find_configs`` is the old
``is_target`` filter over it.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import time

from pegasus.common import BeckService, expose, format_large_number, paths, service_method

ARCHITECTURES = {"llama": "LlamaConfig", "gpt2": "GPT2Config", "bloom": "BloomConfig"}


def config_kwargs(arch: str, hidden_size: int, num_layers: int, num_heads: int, vocab_size: int,
                  max_positions: int = 4096, intermediate_ratio: float = 2.75, kv_heads: int | None = None) -> dict:
    """Architecture-specific config keys for the same four size knobs."""
    if hidden_size % num_heads:
        raise ValueError("[bad_argument] hidden_size must be divisible by num_heads")
    if vocab_size <= 0:
        raise ValueError("[bad_argument] vocab_size must be > 0")
    if arch == "llama":
        return {"hidden_size": hidden_size, "num_hidden_layers": num_layers, "num_attention_heads": num_heads,
                "num_key_value_heads": kv_heads or num_heads,
                "intermediate_size": int(hidden_size * intermediate_ratio),
                "vocab_size": vocab_size, "max_position_embeddings": max_positions, "hidden_act": "silu",
                "rms_norm_eps": 1e-5, "initializer_range": 0.02, "tie_word_embeddings": True}
    if arch == "gpt2":
        return {"n_embd": hidden_size, "n_layer": num_layers, "n_head": num_heads, "vocab_size": vocab_size,
                "n_positions": max_positions}
    if arch == "bloom":
        return {"hidden_size": hidden_size, "n_layer": num_layers, "n_head": num_heads, "vocab_size": vocab_size}
    raise ValueError(f"[bad_argument] arch must be one of {sorted(ARCHITECTURES)}")


CATALOG_FILE = __import__("pathlib").Path(__file__).with_name("configs") / "llm_configs.json"


def estimate_parameters(arch: str, hidden_size: int, num_layers: int, vocab_size: int,
                        intermediate_ratio: float = 2.75, max_positions: int = 4096,
                        num_heads: int | None = None, kv_heads: int | None = None,
                        intermediate_size: int | None = None) -> int:
    """Closed-form parameter count (tied embeddings), no torch needed.

    For llama, grouped-query attention is counted when num_heads and kv_heads
    are given (k and v projections shrink to kv_heads * head_dim).
    """
    h, v = hidden_size, vocab_size
    if arch == "llama":
        inter = intermediate_size or int(h * intermediate_ratio)
        kv_dim = h if not (num_heads and kv_heads) else kv_heads * (h // num_heads)
        per_layer = 2 * h * h + 2 * h * kv_dim + 3 * h * inter + 2 * h
        return v * h + num_layers * per_layer + h
    if arch == "gpt2":
        per_layer = 12 * h * h + 13 * h
        return v * h + max_positions * h + num_layers * per_layer + 2 * h
    if arch == "bloom":
        per_layer = 12 * h * h + 13 * h
        return v * h + 2 * h + num_layers * per_layer + 2 * h
    raise ValueError(f"[bad_argument] arch must be one of {sorted(ARCHITECTURES)}")


def _new_model_from_config(config):
    """Build with real, initialised weights and buffers (no to_empty)."""
    from transformers import AutoModelForCausalLM

    model = AutoModelForCausalLM.from_config(config)
    model.tie_weights()
    return model


def init_check(model, vocab_size: int, seq_len: int = 32, batches: int = 2) -> dict:
    """A freshly initialised model must have finite weights and a loss close to ln(V).

    Catches uninitialised memory, broken label shifting and bad init scales
    before any compute is spent on training.
    """
    import math

    import torch

    finite = all(torch.isfinite(p).all().item() for p in model.parameters())
    expected = math.log(vocab_size)
    losses = []
    model.eval()
    with torch.no_grad():
        for _ in range(batches):
            x = torch.randint(0, vocab_size, (2, seq_len), device=model.device)
            losses.append(float(model(input_ids=x, labels=x).loss))
    loss = sum(losses) / len(losses)
    ok = finite and math.isfinite(loss) and abs(loss - expected) < 0.25 * expected
    return {"ok": ok, "finite_weights": finite, "initial_loss": round(loss, 4),
            "expected_ln_vocab": round(expected, 4)}


def load_catalog() -> list[dict]:
    import json

    with open(CATALOG_FILE, encoding="utf-8") as fh:
        return json.load(fh)


def find_configs(min_params: int, max_params: int, min_hidden_size: int = 0,
                 valid_heads_only: bool = False) -> list[dict]:
    """Andy's is_target() over the catalog: body parameter count in range and hidden_size >= minimum."""
    out = []
    for row in load_catalog():
        c = row["configuration"]
        if not (min_params <= row["total_parameters"] <= max_params and c["hidden_size"] >= min_hidden_size):
            continue
        divisible = c["hidden_size"] % c["num_attention_heads"] == 0
        if valid_heads_only and not divisible:
            continue
        out.append({**c, "total_parameters": row["total_parameters"],
                    "total_parameters_string": row["total_parameters_string"], "heads_divide_hidden": divisible})
    return sorted(out, key=lambda r: r["total_parameters"])


@expose
class ModelFactory(BeckService):
    object_id = "pegasus.model_factory"

    @service_method
    def size_grid(self, arch: str = "llama", vocab_size: int = 32_000, hidden_sizes: list[int] | None = None,
                  layers: list[int] | None = None, min_params: int = 0, max_params: int = 0) -> list[dict]:
        """Parameter counts across a grid of sizes (old _config_generator, without building models)."""
        rows = []
        for h in hidden_sizes or [256, 384, 512, 640, 768, 1024]:
            for n in layers or [2, 4, 8, 12, 16]:
                p = estimate_parameters(arch, h, n, vocab_size)
                if (min_params and p < min_params) or (max_params and p > max_params):
                    continue
                rows.append({"arch": arch, "hidden_size": h, "num_layers": n, "vocab_size": vocab_size,
                             "parameters": p, "parameters_human": format_large_number(p)})
        return sorted(rows, key=lambda r: r["parameters"])

    @service_method
    def create(self, output_dir: str, tokenizer: str, arch: str = "llama", hidden_size: int = 512,
               num_layers: int = 8, num_heads: int = 16, max_positions: int = 4096,
               base_config: str | None = None, dtype: str = "bfloat16", kv_heads: int | None = None,
               intermediate_ratio: float = 2.75) -> dict:
        """Create a freshly initialised model sized for a tokenizer and save it with that tokenizer.

        ``base_config`` copies a Hub model's config first (mk_model used
        repos()[0], a Llama 3 config) and then applies the size overrides.
        ``kv_heads`` < ``num_heads`` gives grouped-query attention (llama).
        The new model is checked before saving: finite weights and an initial
        loss near ln(vocab size), else [bad_init].
        """
        import torch
        from transformers import AutoConfig, AutoTokenizer, BloomConfig, GPT2Config, LlamaConfig

        tok = AutoTokenizer.from_pretrained(paths.model_ref(tokenizer))
        vocab = len(tok)
        overrides = config_kwargs(arch, hidden_size, num_layers, num_heads, vocab, max_positions,
                                   intermediate_ratio, kv_heads)
        if base_config:
            config = AutoConfig.from_pretrained(base_config)
            for k, v in overrides.items():
                setattr(config, k, v)
            rope = getattr(config, "rope_scaling", None)
            if isinstance(rope, dict) and "original_max_position_embeddings" in rope:
                rope["original_max_position_embeddings"] = min(rope["original_max_position_embeddings"], max_positions)
        else:
            config = {"llama": LlamaConfig, "gpt2": GPT2Config, "bloom": BloomConfig}[arch](**overrides)
        for attr in ("bos_token_id", "eos_token_id", "pad_token_id"):
            value = getattr(tok, attr, None)
            if value is not None:
                setattr(config, attr, value)
        config.torch_dtype = getattr(torch, dtype)
        model = _new_model_from_config(config)
        check = init_check(model, vocab)
        if not check["ok"]:
            raise RuntimeError(f"[bad_init] {check}")
        out = paths.ensure_dir(output_dir)
        model.save_pretrained(str(out))
        tok.save_pretrained(str(out))
        n = model.num_parameters()
        return {"output_dir": str(out), "arch": arch, "parameters": n, "parameters_human": format_large_number(n),
                "vocab_size": vocab, "init_check": check, "config": config.to_dict()}

    @service_method
    def recommend_vocab(self, num_parameters: int) -> dict:
        """Andy's vocabulary-size guide (configs/vocab_guide.json): the range for the nearest model size."""
        import json

        with open(CATALOG_FILE.with_name("vocab_guide.json"), encoding="utf-8") as fh:
            guide = json.load(fh)["guide"]
        row = min(guide, key=lambda g: abs(g["parameters"] - num_parameters))
        return {"num_parameters": num_parameters, "nearest_model_size": row["model_size"],
                "vocab_min": row["vocab_min"], "vocab_max": row["vocab_max"]}

    @service_method
    def find_configs(self, min_params: int, max_params: int, min_hidden_size: int = 0,
                     valid_heads_only: bool = False, limit: int = 50) -> list[dict]:
        """Search Andy's 1,920-config size catalog (body parameters, embeddings excluded)."""
        return find_configs(min_params, max_params, min_hidden_size, valid_heads_only)[:limit]

    @service_method
    def summary(self, model_dir: str) -> dict:
        """Config and parameter count of a saved model, without loading weights."""
        from accelerate import init_empty_weights
        from transformers import AutoConfig, AutoModelForCausalLM

        ref = paths.model_ref(model_dir)
        config = AutoConfig.from_pretrained(ref)
        with init_empty_weights():
            model = AutoModelForCausalLM.from_config(config)
        model.tie_weights()  # from_config leaves tied embeddings separate until tied, which double counts them
        n = model.num_parameters()
        return {"model": model_dir, "model_type": config.model_type, "parameters": n,
                "parameters_human": format_large_number(n), "config": config.to_dict()}

    @service_method
    def download(self, model_id: str, output_dir: str | None = None, allow_patterns: list[str] | None = None) -> dict:
        """Snapshot a Hub model into the data root (models/download_model)."""
        from huggingface_hub import snapshot_download

        target = paths.ensure_dir(output_dir or f"downloaded_models/{model_id.lower()}")
        local = snapshot_download(model_id, local_dir=str(target), allow_patterns=allow_patterns)
        return {"model_id": model_id, "output_dir": str(local)}

    @service_method
    def smoke_generate(self, model_dir: str, prompt: str = "A Verb", max_new_tokens: int = 50,
                       temperature: float = 0.1) -> dict:
        """Load a saved model and sample a short continuation (the copied check-block)."""
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        ref = paths.model_ref(model_dir)
        tok = AutoTokenizer.from_pretrained(ref)
        model = AutoModelForCausalLM.from_pretrained(ref)
        enc = tok(prompt, add_special_tokens=False, return_token_type_ids=False, return_tensors="pt")
        t0 = time.time()
        with torch.no_grad():
            out = model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=True, temperature=temperature,
                                 remove_invalid_values=True, pad_token_id=tok.pad_token_id or tok.eos_token_id)
        text = tok.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True)
        return {"model": model_dir, "prompt": prompt, "text": text, "seconds": round(time.time() - t0, 3)}
