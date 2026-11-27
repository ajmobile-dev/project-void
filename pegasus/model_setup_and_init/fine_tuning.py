"""FineTuningService: full fine-tunes, LoRA/QLoRA SFT and adapter merging.

Consolidates fine-tuning_gpt/_test1 and _test2 (GPT-2 full fine-tune on
structured-output pairs), fine-tuning_llama-3.2-1B/{fine-tuning2.py, _test1,
_test2, ft_training3, _test_ft_strctrd_output}, quantized_models/_test2 and
llama_vision/_main_3 (text part).

Fixed on the way:

* Several scripts passed ``max_seq_length``, ``dataset_text_field`` and
  ``tokenizer`` straight to ``SFTTrainer``/``TrainingArguments``; current TRL
  takes them through ``SFTConfig`` and ``processing_class``.
* ft_training3 set ``use_cpu=True`` together with 4-bit bitsandbytes and the
  paged 8-bit optimizer, which only run on CUDA. QLoRA now requires a GPU and
  says so.
* _test_ft_strctrd_output wrote Llama 3 chat tokens by hand; the tokenizer's
  chat template is used instead.

* (Luther, 2026-11-27) ``full_finetune`` used DataCollatorForLanguageModeling
  with pad_token == eos_token, which masks every EOS label, so fine-tuned
  models never learned to stop; it now uses collate_causal like pretraining.
  The real-time counterpart (warm base model, hot-swapped adapters) is
  SpotFineTuneService in spot_finetune.py.

Datasets are JSON/JSONL files under the data root with either a ``text``
field or a ``messages`` list (see configs/example_chat_dataset.json, the old
fine-tuning_llama-3.2-1B/data/dataset.json).

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import time

from pegasus.common import BeckService, expose, paths, service_method

from .collate import collate_causal

LORA_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def _load_json_dataset(path: str):
    from datasets import load_dataset

    return load_dataset("json", data_files=str(paths.resolve(path, must_exist=True)), split="train")


@expose
class FineTuningService(BeckService):
    object_id = "pegasus.fine_tuning"
    tier = "gpu"
    requirements = ("torch", "transformers", "datasets", "peft", "trl")

    @service_method(risk="write")
    def full_finetune(self, model: str, dataset_path: str, output_dir: str, max_steps: int = 30,
                      learning_rate: float = 5e-5, batch_size: int = 4, max_length: int = 128) -> dict:
        """Full-weight causal-LM fine-tune on a 'text' dataset (fine-tuning_gpt)."""
        from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments

        ref = paths.model_ref(model)
        tok = AutoTokenizer.from_pretrained(ref)
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        ds = _load_json_dataset(dataset_path)
        if "text" not in ds.column_names:
            raise ValueError("[bad_dataset] full_finetune needs a 'text' field")
        eos = tok.eos_token or ""
        ds = ds.map(lambda b: tok([t if t.endswith(eos) else t + eos for t in b["text"]], truncation=True,
                                  max_length=max_length, return_token_type_ids=False),
                    batched=True, remove_columns=ds.column_names)
        out = str(paths.ensure_dir(output_dir))
        trainer = Trainer(
            model=AutoModelForCausalLM.from_pretrained(ref),
            args=TrainingArguments(output_dir=out, max_steps=max_steps, learning_rate=learning_rate,
                                   per_device_train_batch_size=batch_size, logging_steps=max(1, max_steps // 10),
                                   warmup_steps=max(1, round(0.03 * max_steps)), save_strategy="no",
                                   remove_unused_columns=False, report_to="none"),
            train_dataset=ds,
            data_collator=lambda feats: collate_causal(feats, tok.pad_token_id),
            processing_class=tok,
        )
        t0 = time.time()
        metrics = trainer.train().metrics
        trainer.save_model(out)
        tok.save_pretrained(out)
        return {"output_dir": out, "metrics": dict(metrics), "seconds": round(time.time() - t0, 1)}

    @service_method(risk="write")
    def lora_sft(self, model: str, dataset_path: str, output_dir: str, quantize_4bit: bool = True,
                 max_steps: int = 100, learning_rate: float = 2e-4, batch_size: int = 2,
                 gradient_accumulation_steps: int = 4, max_seq_length: int = 1024, lora_r: int = 16,
                 lora_alpha: int = 32, lora_dropout: float = 0.05, target_modules: list[str] | None = None) -> dict:
        """LoRA (or QLoRA with quantize_4bit) supervised fine-tune; saves the adapter.

        The dataset may have 'messages' (chat; the tokenizer's chat template is
        applied) or 'text'.
        """
        import torch
        from peft import LoraConfig, prepare_model_for_kbit_training
        from transformers import AutoModelForCausalLM, AutoTokenizer
        from trl import SFTConfig, SFTTrainer

        cuda = torch.cuda.is_available()
        if quantize_4bit and not cuda:
            raise RuntimeError("[needs_gpu] 4-bit QLoRA needs CUDA; pass quantize_4bit=False for CPU LoRA")
        ref = paths.model_ref(model)
        tok = AutoTokenizer.from_pretrained(ref)
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        tok.padding_side = "right"
        kwargs = {"device_map": "auto"} if cuda else {}
        if quantize_4bit:
            from transformers import BitsAndBytesConfig

            kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16,
                bnb_4bit_use_double_quant=True)
        mdl = AutoModelForCausalLM.from_pretrained(ref, dtype=torch.bfloat16 if cuda else torch.float32, **kwargs)
        if quantize_4bit:
            mdl = prepare_model_for_kbit_training(mdl)
        ds = _load_json_dataset(dataset_path)
        if "messages" not in ds.column_names and "text" not in ds.column_names:
            raise ValueError("[bad_dataset] need a 'messages' or 'text' field")
        out = str(paths.ensure_dir(output_dir))
        bf16 = cuda and torch.cuda.is_bf16_supported()
        args = SFTConfig(output_dir=out, max_steps=max_steps, learning_rate=learning_rate,
                         per_device_train_batch_size=batch_size,
                         gradient_accumulation_steps=gradient_accumulation_steps,
                         logging_steps=max(1, max_steps // 10), lr_scheduler_type="cosine",
                         warmup_steps=max(1, round(0.03 * max_steps)),
                         bf16=bf16, optim="paged_adamw_8bit" if quantize_4bit else "adamw_torch",
                         max_length=max_seq_length, save_strategy="no", report_to="none",
                         gradient_checkpointing=quantize_4bit)
        peft_cfg = LoraConfig(r=lora_r, lora_alpha=lora_alpha, lora_dropout=lora_dropout, bias="none",
                              task_type="CAUSAL_LM", target_modules=target_modules or LORA_TARGETS)
        trainer = SFTTrainer(model=mdl, args=args, train_dataset=ds, processing_class=tok, peft_config=peft_cfg)
        t0 = time.time()
        metrics = trainer.train().metrics
        trainer.model.save_pretrained(out)
        tok.save_pretrained(out)
        return {"adapter_dir": out, "base_model": model, "quantized": quantize_4bit, "metrics": dict(metrics),
                "seconds": round(time.time() - t0, 1)}

    @service_method(risk="write")
    def merge_adapter(self, base_model: str, adapter_dir: str, output_dir: str) -> dict:
        """Merge a LoRA adapter into full-precision base weights (fine-tuning2.py)."""
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer

        base = AutoModelForCausalLM.from_pretrained(paths.model_ref(base_model), dtype=torch.float16)
        merged = PeftModel.from_pretrained(base, str(paths.resolve(adapter_dir, must_exist=True))).merge_and_unload()
        out = str(paths.ensure_dir(output_dir))
        merged.save_pretrained(out)
        AutoTokenizer.from_pretrained(str(paths.resolve(adapter_dir))).save_pretrained(out)
        return {"output_dir": out, "parameters": merged.num_parameters()}
