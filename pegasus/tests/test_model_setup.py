import pytest

from pegasus.model_setup_and_init.dataset_service import DatasetService, load_catalog
from pegasus.model_setup_and_init.model_factory import ModelFactory, config_kwargs, estimate_parameters
from pegasus.model_setup_and_init.pretraining import PretrainingService, TrainConfig, compute_max_steps
from pegasus.model_setup_and_init.token_counter import TokenCounterService, count_texts, count_tokenized_rows
from pegasus.model_setup_and_init.tokenizer_service import TokenizerService, iter_corpus


def test_count_texts_never_pads(fake_tokenizer):
    stats = count_texts(fake_tokenizer, ["a b c", "  ", "d e"], add_special_tokens=False)
    assert stats["tokens"] == 5 and stats["rows"] == 2 and stats["words"] == 5
    assert count_texts(fake_tokenizer, ["a b"], add_special_tokens=True)["tokens"] == 4


def test_tokenized_count_uses_attention_mask_not_id_sum():
    rows = [{"input_ids": [500, 600, 0, 0], "attention_mask": [1, 1, 0, 0]}, {"input_ids": [7, 8, 9]}]
    out = count_tokenized_rows(rows)
    # the old count_tokenized_dataset_tokens returned sum(ids) = 1124 here
    assert out == {"rows": 2, "tokens": 5, "pad_tokens": 2, "tokens_human": "5"}


def test_token_counter_service_with_injected_tokenizer(data_root, fake_tokenizer):
    (data_root / "corpus").mkdir()
    (data_root / "corpus" / "a.txt").write_text("one two\n\nthree\n")
    (data_root / "corpus" / "b.txt").write_text("four five six\n")
    svc = TokenCounterService(tokenizer_loader=lambda name: fake_tokenizer)
    assert svc.count_text("x y z") == 3
    assert svc.count_texts(["a", "b c"])["tokens"] == 3
    out = svc.count_text_files("corpus")
    assert out["tokens"] == 6 and [f["tokens"] for f in out["files"]] == [3, 3]
    assert svc.estimate_pretraining_time(100_000_000, 1_000_000_000, 1e10)["hours"] == pytest.approx(16666.67, 0.01)


def test_gpt2_parameter_estimate_matches_gpt2_small():
    assert estimate_parameters("gpt2", 768, 12, 50257, max_positions=1024) == 124_439_808


def test_config_kwargs_validation():
    with pytest.raises(ValueError):
        config_kwargs("llama", 500, 8, 16, 32000)  # not divisible
    with pytest.raises(ValueError):
        config_kwargs("llama", 512, 8, 16, 0)  # the old vocab_size=0 default
    assert config_kwargs("llama", 512, 8, 16, 32000)["intermediate_size"] == 1408


def test_size_grid_filters_and_sorts():
    rows = ModelFactory().size_grid("llama", 32000, [256, 512], [2, 4], max_params=40_000_000)
    assert [r["parameters"] for r in rows] == sorted(r["parameters"] for r in rows)
    assert all(r["parameters"] <= 40_000_000 for r in rows)


def test_pretraining_plan_uses_the_batch_size_it_trains_with():
    cfg = TrainConfig(per_device_train_batch_size=4, gradient_accumulation_steps=4, max_seq_length=512)
    assert compute_max_steps(8_192_000, cfg) == 1000
    plan = PretrainingService().plan(8_192_000, {"per_device_train_batch_size": 4})
    assert plan["max_steps"] == 1000 and plan["tokens_per_step"] == 8192
    with pytest.raises(ValueError):
        TrainConfig.from_dict({"learning_rat": 1})


def test_dataset_catalog_and_legacy_ids():
    cat = load_catalog()
    assert {"fineweb-edu", "ultra-fineweb", "ultrachat"} <= set(cat)
    assert all("path" in v["load"] for v in cat.values())
    assert DatasetService().catalog() == cat
    assert "dataset_server" in DatasetService.legacy_object_ids
    assert "standalone-tokenizer" in TokenizerService.legacy_object_ids


def test_iter_corpus_skips_blanks_and_limits(data_root):
    f = data_root / "c.txt"
    f.write_text("a\n\n b \nc\n")
    assert list(iter_corpus([f])) == ["a", "b", "c"]
    assert list(iter_corpus([f], max_lines=2)) == ["a", "b"]


# ---- added after reading Gideon's notes and Andy's catalog ----------------------------------------
def test_gqa_estimate_matches_transformers_counts():
    # values from transformers LlamaConfig/AutoModelForCausalLM (tied embeddings, vocab 32000)
    assert estimate_parameters("llama", 512, 12, 32000, num_heads=8, kv_heads=4, intermediate_size=1536) == 54_145_536
    assert estimate_parameters("llama", 384, 8, 32000, num_heads=6, kv_heads=6, intermediate_size=1024) == 26_450_304


def test_andys_catalog_lookup():
    from pegasus.model_setup_and_init.model_factory import find_configs, load_catalog

    cat = load_catalog()
    assert len(cat) == 1920
    rows = find_configs(10_000_000, 12_000_000, min_hidden_size=500)
    assert rows and all(10_000_000 <= r["total_parameters"] <= 12_000_000 and r["hidden_size"] >= 500 for r in rows)
    assert rows == sorted(rows, key=lambda r: r["total_parameters"])
    assert "heads_divide_hidden" in rows[0]


def test_collator_keeps_eos_labels_and_masks_padding():
    pytest.importorskip("torch")
    from pegasus.model_setup_and_init.pretraining import collate_causal

    eos = 2  # also the pad id, as with GPT-2 style tokenizers
    feats = [{"input_ids": [5, 6, eos, 7]}, {"input_ids": [8, eos], "attention_mask": [1, 1]}]
    batch = collate_causal(feats, pad_id=eos)
    assert batch["labels"].tolist() == [[5, 6, eos, 7], [8, eos, -100, -100]]
    assert batch["attention_mask"].tolist() == [[1, 1, 1, 1], [1, 1, 0, 0]]


def test_plan_reports_chinchilla_budget():
    plan = PretrainingService().plan(20_480, {"per_device_train_batch_size": 1, "max_seq_length": 512,
                                              "gradient_accumulation_steps": 4}, num_parameters=61_000_000)
    assert plan["max_steps"] == 10  # the old runs: 10 steps = 20,480 tokens
    assert plan["chinchilla_tokens"] == 1_220_000_000 and plan["fraction_of_chinchilla"] < 0.0001


def test_job_runner_reports_success_and_failure():
    from pegasus.common.jobs import JobRunner

    runner = JobRunner()
    ok = runner.wait(runner.start("ok", lambda: {"x": 1})["job_id"], timeout=5)
    bad = runner.wait(runner.start("bad", lambda: 1 / 0)["job_id"], timeout=5)
    assert ok["status"] == "completed" and ok["result"] == {"x": 1}
    assert bad["status"] == "failed" and "ZeroDivisionError" in bad["error"]
    assert {j["name"] for j in runner.list()} == {"ok", "bad"}
