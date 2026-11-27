"""Offline CPU end-to-end runs of the merged training stack (Luther, 2026-11-27).

Skipped unless torch, transformers, datasets, tokenizers, peft, trl and accelerate are installed.
Everything is tiny (a 2-layer, 64-wide Llama on a synthetic corpus) so the whole file runs in about a minute.
"""

from __future__ import annotations

import json
import math
import random
import time

import pytest

for _mod in ("torch", "transformers", "datasets", "tokenizers", "peft", "trl", "accelerate"):
    pytest.importorskip(_mod)

WORDS = ("the cat sat on a mat and the dog ran to the park while birds sang in tall green trees near "
         "a quiet river under the warm sun").split()
TINY = {"hidden_size": 64, "num_layers": 2, "num_heads": 4, "kv_heads": 2, "max_positions": 128}


@pytest.fixture
def corpus(data_root):
    rng = random.Random(0)
    d = data_root / "corpus"
    d.mkdir()
    with open(d / "stories.txt", "w") as fh:
        for _ in range(1500):
            fh.write(" ".join(rng.choice(WORDS) for _ in range(rng.randint(6, 14))) + ".\n")
    return "corpus"


def pretrain_config(**extra) -> dict:
    cfg = {"max_steps": 60, "learning_rate": 3e-3, "per_device_train_batch_size": 8,
           "gradient_accumulation_steps": 1, "max_seq_length": 64, "eval_steps": 30, "save_steps": 30,
           "save_total_limit": 1, "logging_steps": 5, "eval_fraction": 0.1, "use_cpu": True,
           "probe_prompts": ["the cat", "a dog"]}
    cfg.update(extra)
    return cfg


def test_pipeline_scratch_to_spot_tune(corpus, data_root):
    from pegasus.model_setup_and_init.pipeline import PipelineService

    report = PipelineService().run({
        "workdir": "pipelines/tiny",
        "corpus": corpus,
        "tokenizer": {"vocab_size": 320},
        "dataset": {"block_size": 64, "num_proc": 1},
        "model": TINY,
        "pretrain": pretrain_config(lr_scheduler_type="wsd"),
        "gate": {"enforce": False},
        "spot": {"samples": [{"prompt": "System status: ", "completion": "all nominal."}] * 4,
                 "adapter_name": "persona_v1", "max_steps": 20, "learning_rate": 5e-3, "max_length": 64},
    })
    steps = report["steps"]
    assert all(steps[s]["ok"] for s in ("tokenizer", "dataset", "model", "pretrain", "gate", "spot")), steps
    init = steps["model"]["result"]["init_check"]
    assert init["ok"] and abs(init["initial_loss"] - init["expected_ln_vocab"]) < 0.25 * init["expected_ln_vocab"]
    m = steps["pretrain"]["result"]["metrics"]
    assert m["schedule"]["lr_scheduler_type"] == "warmup_stable_decay"
    assert m["eval_loss"] < 0.7 * m["initial_eval_loss"], m  # the model learned something
    assert m["eval_bits_per_byte"] is not None and m["eval_bits_per_byte"] > 0
    assert "readiness" in steps["pretrain"]["result"] and isinstance(steps["pretrain"]["result"]["spikes"], list)
    spot = steps["spot"]["result"]
    assert spot["format"] == "prompt_completion" and spot["steps"] == 20 and "ab_test" in spot
    assert report["status"] in ("completed", "completed_gate_not_met")
    saved = json.loads((data_root / "pipelines" / "tiny" / "pipeline_report.json").read_text())
    assert saved["status"] == report["status"]


def test_gate_blocks_spot_tuning_when_enforced(corpus):
    from pegasus.model_setup_and_init.pipeline import PipelineService

    report = PipelineService().run({
        "workdir": "pipelines/gated", "corpus": corpus, "tokenizer": {"vocab_size": 320},
        "dataset": {"block_size": 64, "num_proc": 1}, "model": TINY,
        "pretrain": pretrain_config(max_steps=2, eval_steps=2, save_steps=2),
        "gate": {"ppl_threshold": 1.0},
        "spot": {"samples": [{"text": "hello"}]},
    })
    assert report["status"] == "gate_failed"
    assert report["steps"]["spot"]["skipped"] and report["steps"]["gate"]["result"]["ready"] is False


@pytest.fixture
def tiny_model(corpus):
    from pegasus.model_setup_and_init.model_factory import ModelFactory
    from pegasus.model_setup_and_init.tokenizer_service import TokenizerService

    TokenizerService().train_bpe(corpus, "tok", vocab_size=320)
    ModelFactory().create("base", "tok", **TINY)
    return "base"


def test_collate_keeps_eos_trainable_where_the_hf_collator_masks_it(tiny_model, data_root):
    from transformers import AutoTokenizer, DataCollatorForLanguageModeling

    from pegasus.model_setup_and_init.collate import collate_causal

    tok = AutoTokenizer.from_pretrained(str(data_root / tiny_model))
    tok.pad_token = tok.eos_token
    ids = tok("the cat sat")["input_ids"] + [tok.eos_token_id]
    ours = collate_causal([{"input_ids": ids}], tok.pad_token_id)
    theirs = DataCollatorForLanguageModeling(tok, mlm=False)([{"input_ids": ids}])
    assert int(ours["labels"][0, -1]) == tok.eos_token_id
    assert int(theirs["labels"][0, -1]) == -100  # the defect both predecessors had somewhere


def test_full_finetune_runs_with_eos_preserving_collator(tiny_model, data_root):
    from pegasus.model_setup_and_init.fine_tuning import FineTuningService

    (data_root / "ft.json").write_text(json.dumps([{"text": "the cat sat on a mat."}] * 8))
    out = FineTuningService().full_finetune(tiny_model, "ft.json", "ft_out", max_steps=3, batch_size=4)
    assert (data_root / "ft_out" / "config.json").exists() and out["metrics"]["train_loss"] > 0


def test_spot_service_ab_save_reload_merge(tiny_model, data_root):
    import torch

    from pegasus.model_setup_and_init.spot_finetune import SpotFineTuneService

    svc = SpotFineTuneService()
    if not torch.cuda.is_available():
        with pytest.raises(RuntimeError, match=r"\[needs_gpu\]"):
            svc.load_base_model(tiny_model, quantize_4bit=True)
    loaded = svc.load_base_model(tiny_model)
    assert loaded["preflight"]["ok"]
    trained = svc.spot_finetune([{"prompt": "System status: ", "completion": "all nominal."}] * 4, "persona",
                                max_steps=40, learning_rate=1e-2, max_length=64)
    assert (data_root / "spot_adapters" / "persona" / "adapter_config.json").exists()
    assert trained["adapter_dir"].endswith("spot_adapters/persona")
    ab = svc.compare("System status: ", "persona", max_new_tokens=8)
    assert ab["changed"], ab  # the adapter changes greedy output
    assert svc.generate("System status: ", use_base_only=True, max_new_tokens=8, temperature=0)["completion"] == \
        ab["base"]
    assert svc.status()["active_adapter"] == "persona"  # base-only generation restored the adapter
    assert svc.switch_adapter(None)["active_adapter"] is None
    with pytest.raises(KeyError):
        svc.switch_adapter("missing")

    other = SpotFineTuneService()
    other.load_base_model(tiny_model)
    other.load_saved_adapter("persona", trained["adapter_dir"])
    reloaded = other.compare("System status: ", "persona", max_new_tokens=8)
    assert reloaded["adapter_completion"] == ab["adapter_completion"]

    merged = svc.merge_and_export("persona", "merged")
    assert merged["parameters"] == loaded["parameters"]
    from transformers import AutoModelForCausalLM, AutoTokenizer

    m = AutoModelForCausalLM.from_pretrained(str(data_root / "merged"))
    t = AutoTokenizer.from_pretrained(str(data_root / "merged"))
    enc = t("System status: ", return_tensors="pt")
    with torch.no_grad():
        out = m.generate(**enc, max_new_tokens=8, do_sample=False, pad_token_id=t.pad_token_id or t.eos_token_id)
    assert t.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True) == ab["adapter_completion"]


def test_pretrain_job_reports_progress_and_cancels(tiny_model, corpus):
    from pegasus.model_setup_and_init.dataset_service import DatasetService
    from pegasus.model_setup_and_init.pretraining import PretrainingService

    DatasetService().build_packed_dataset(corpus, "packed", tokenizer=tiny_model, block_size=64, num_proc=1)
    svc = PretrainingService()
    job = svc.start_pretrain_job(tiny_model, "packed", "run", pretrain_config(max_steps=5000, logging_steps=1,
                                                                              eval_steps=5000, save_steps=5000))
    deadline = time.time() + 120
    while time.time() < deadline and not svc.job_status(job["job_id"])["progress"].get("step"):
        time.sleep(0.2)
    assert svc.job_status(job["job_id"])["progress"]["step"] > 0
    svc.cancel_job(job["job_id"])
    final = svc._jobs.wait(job["job_id"], timeout=180)
    assert final["status"] == "cancelled", final.get("error")
    assert final["result"]["global_step"] < 5000 and final["result"]["metrics"]["eval_loss"] > 0
    assert math.isfinite(final["result"]["metrics"]["eval_loss"])
