"""Training-side merge logic that needs no ML libraries (Luther, 2026-11-27)."""

from __future__ import annotations

import math

import pytest

from pegasus.model_setup_and_init.model_factory import (
    PRESETS,
    ModelFactory,
    config_kwargs,
    estimate_parameters,
    get_preset,
    vocab_warnings,
)
from pegasus.model_setup_and_init.pipeline import PipelineService, validate_spec
from pegasus.model_setup_and_init.pretraining import (
    SpikeMonitor,
    TrainConfig,
    bits_per_byte,
    distinct_ratio,
    readiness,
    scheduler_settings,
)
from pegasus.model_setup_and_init.spot_finetune import check_adapter_name, format_samples
from pegasus.model_setup_and_init.tokenizer_service import align_vocab


def test_presets_are_named_for_their_real_size():
    exact = {"llama-26m": 26_450_304, "llama-54m": 54_145_536, "llama-113m": 112_678_656, "llama-303m": 303_350_784}
    rows = {r["preset"]: r for r in ModelFactory().list_presets(32_000)}
    assert {k: rows[k]["parameters"] for k in exact} == exact
    for name, n in exact.items():
        assert abs(n / 1e6 - int(name.split("-")[1][:-1])) < 1  # the name is the size, rounded
    assert rows["llama-54m"]["formerly"] == "tiny-65M"
    assert get_preset("tiny-65M") == get_preset("llama-54m")  # Gideon's names still resolve
    with pytest.raises(ValueError):
        get_preset("giant-1T")
    assert set(PRESETS) == set(exact)


def test_config_kwargs_validates_gqa_and_intermediate():
    cfg = config_kwargs("llama", 512, 12, 8, 32_000, kv_heads=4, intermediate_size=1536)
    assert cfg["num_key_value_heads"] == 4 and cfg["intermediate_size"] == 1536
    with pytest.raises(ValueError):
        config_kwargs("llama", 512, 12, 8, 32_000, kv_heads=3)
    assert estimate_parameters("gpt2", 768, 12, 50_257, max_positions=1024) == 124_439_808


def test_vocab_warnings_flag_the_old_141k_vocabulary():
    warnings = vocab_warnings(61_000_000, 141_888, 1360)
    assert any(w.startswith("embedding_heavy") for w in warnings)
    # Andy's guide puts ~50M models at 4k-16k tokens, so a 32k vocabulary is flagged (a warning, not an error)
    assert vocab_warnings(54_145_536, 32_000, 512) == [
        "vocab_outside_guide: Andy's guide suggests 4000-16000 tokens for ~50M parameters"]
    assert vocab_warnings(54_145_536, 16_000, 512) == []


def test_align_vocab():
    assert align_vocab(32_000) == 32_000 and align_vocab(32_001) == 32_064 and align_vocab(300, 1) == 300


def test_train_config_rejects_removed_and_bad_options():
    with pytest.raises(ValueError, match="unknown training options"):
        TrainConfig.from_dict({"overwrite_output_dir": True})
    with pytest.raises(ValueError):
        TrainConfig.from_dict({"warmup_ratio": 1.5})


def test_wsd_schedule_settings():
    cfg = TrainConfig.from_dict({"lr_scheduler_type": "wsd", "warmup_ratio": 0.05, "decay_fraction": 0.2})
    s = scheduler_settings(cfg, 1000)
    assert s == {"lr_scheduler_type": "warmup_stable_decay", "warmup_steps": 50,
                 "lr_scheduler_kwargs": {"num_decay_steps": 200, "min_lr_ratio": 0.0}}
    assert scheduler_settings(TrainConfig(), 1000) == {"lr_scheduler_type": "cosine", "warmup_steps": 50}
    tiny = scheduler_settings(TrainConfig.from_dict({"lr_scheduler_type": "wsd", "decay_fraction": 1.0}), 4)
    assert tiny["lr_scheduler_kwargs"]["num_decay_steps"] <= 4 - tiny["warmup_steps"]


def test_spike_monitor():
    m = SpikeMonitor(factor=3.0, warmup_logs=2)
    for step in range(5):
        assert m.update(step, grad_norm=1.0, loss=5.0) == []
    spikes = m.update(6, grad_norm=10.0, loss=5.1)
    assert spikes == [{"step": 6, "metric": "grad_norm", "value": 10.0, "average": 1.0, "kind": "spike"}]
    assert m.update(7, grad_norm=float("nan"))[0]["kind"] == "non_finite"
    assert m.update(8, grad_norm=None) == []


def test_bits_per_byte_and_readiness():
    assert bits_per_byte(math.log(2) * 4, 4.0) == 1.0  # 4 bits/token over 4 bytes/token
    assert bits_per_byte(float("nan"), 3.0) is None and bits_per_byte(1.0, 0) is None
    assert distinct_ratio(["a b c d"]) == 1.0
    assert distinct_ratio(["the the the the the the"]) < 0.3
    ok = readiness(12.0, ["a cat sat on a mat", "she walked to the shop"], 20.0)
    assert ok["ready"] and ok["reasons"] == []
    bad = readiness(150.0, ["x x x x x x x"], 20.0)
    assert not bad["ready"] and len(bad["reasons"]) == 2
    assert not readiness(None, ["fine text here"])["ready"]


def test_spot_sample_formats():
    class Tok:
        eos_token = "</s>"
        chat_template = None

    rows, kind = format_samples([{"prompt": "Q: ", "completion": "A"}], Tok())
    assert kind == "prompt_completion" and rows == [{"prompt": "Q: ", "completion": "A"}]
    rows, kind = format_samples([{"text": "hi"}, {"messages": [{"role": "user", "content": "yo"}]}], Tok())
    assert kind == "text" and rows[0]["text"] == "hi</s>" and rows[1]["text"] == "USER: yo</s>"
    with pytest.raises(ValueError):
        format_samples([], Tok())
    with pytest.raises(ValueError):
        format_samples([{"bogus": 1}], Tok())
    assert check_adapter_name("persona_v1") == "persona_v1"
    for bad in ("../escape", "", "a/b", "x" * 80):
        with pytest.raises(ValueError):
            check_adapter_name(bad)


def test_pipeline_spec_validation_and_plan():
    with pytest.raises(ValueError, match="unknown spec keys"):
        validate_spec({"workdir": "w", "corpus": "c", "surprise": 1})
    with pytest.raises(ValueError):
        validate_spec({"corpus": "c"})
    with pytest.raises(ValueError):
        validate_spec({"workdir": "w", "corpus": "c", "spot": {"adapter_name": "x"}})
    with pytest.raises(ValueError):
        validate_spec({"workdir": "w", "corpus": "c", "pretrain": {"warmup_ratio": 3}})
    plan = PipelineService().plan({"workdir": "w", "corpus": "c", "model": {"preset": "llama-26m"},
                                   "tokenizer": {"vocab_size": 32_000}})
    assert plan["steps"] == ["tokenizer", "dataset", "model", "pretrain", "gate"]
    assert plan["model_estimate"]["parameters"] == 26_450_304
