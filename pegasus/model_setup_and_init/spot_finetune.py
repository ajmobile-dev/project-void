"""SpotFineTuneService: real-time LoRA on a warm base model, with hot-swappable adapters.

Gideon's idea (gideons_gold_standard/training/spot_finetune_service.py), kept
on the GPU tier (void-0) and decoupled from the broker:

* the base model (a scratch-pretrained checkpoint or a Hub model) stays loaded;
* a few examples sent over Pyro5 (``messages``, ``prompt``/``completion`` or
  ``text``) train a named LoRA adapter in seconds;
* adapters are hot-swapped (``switch_adapter``), compared with the bare base
  model (``compare`` / ``generate(use_base_only=True)``), saved, reloaded and
  merged into standalone weights (``merge_and_export``).

Fixed and changed while merging (Luther, 2026-11-27):

* Paths go through the data-root guard; adapters live under
  ``$PEGASUS_DATA_ROOT/spot_adapters`` (``PEGASUS_SPOT_ADAPTER_DIR``), not
  a hard-coded /python/spot_adapters created when the class was instantiated.
* PEFT saves a non-default adapter into ``<dir>/<adapter_name>``; Gideon's
  registry recorded ``<dir>``, so reloading or merging a saved adapter
  failed. The real location is detected after saving.
* ``warmup_ratio`` (removed in transformers 5) became integer warmup steps.
* 4-bit QLoRA refuses to start without CUDA ([needs_gpu]); loading a base
  model runs the memory preflight first ([insufficient_vram]).
* Uniform ``prompt``/``completion`` batches train on the completion only
  (TRL's prompt-completion format); other batches are rendered to text with
  the tokenizer's chat template, ending in EOS.
* Base-only generation uses PEFT's ``disable_adapter()`` context, so the
  active adapter is always restored, even after an error.
* Long updates can run as jobs (``start_spot_finetune_job``) with progress
  and cancellation, like pretraining.

Author: Luther (Claude, Claude Code), 2026-11-27, from Gideon's design.
"""

from __future__ import annotations

import gc
import pathlib
import re
import threading
import time
from typing import Callable

from pegasus.common import BeckService, env, expose, paths, service_method
from pegasus.common import preflight as pf
from pegasus.common.errors import error
from pegasus.common.jobs import JobRunner

ADAPTER_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
LORA_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
TRAIN_OPTIONS = {"max_steps", "learning_rate", "batch_size", "gradient_accumulation_steps", "max_length", "lora_r",
                 "lora_alpha", "lora_dropout", "target_modules"}


def check_adapter_name(name: str) -> str:
    if not isinstance(name, str) or not ADAPTER_NAME.match(name):
        raise error("bad_argument", f"adapter name {name!r} must match {ADAPTER_NAME.pattern}")
    return name


def format_samples(samples: list[dict], tokenizer) -> tuple[list[dict], str]:
    """Normalise RPC samples into a TRL dataset: ("prompt_completion", rows) or ("text", rows)."""
    if not samples:
        raise error("bad_argument", "at least one training sample is required")
    for i, item in enumerate(samples):
        if not isinstance(item, dict) or not ({"messages"} <= set(item) or {"prompt", "completion"} <= set(item)
                                              or "text" in item):
            raise error("bad_argument", f"sample {i} needs 'messages', 'prompt'+'completion' or 'text'")
    if all("prompt" in s and "completion" in s and "messages" not in s for s in samples):
        return [{"prompt": str(s["prompt"]), "completion": str(s["completion"])} for s in samples], "prompt_completion"
    eos = tokenizer.eos_token or ""
    rows = []
    for item in samples:
        if "messages" in item:
            if getattr(tokenizer, "chat_template", None):
                text = tokenizer.apply_chat_template(item["messages"], tokenize=False, add_generation_prompt=False)
            else:
                text = "\n".join(f"{m.get('role', 'user').upper()}: {m.get('content', '')}" for m in item["messages"])
        elif "prompt" in item:
            text = f"{item['prompt']}{item['completion']}"
        else:
            text = str(item["text"])
        rows.append({"text": text if not eos or text.endswith(eos) else text + eos})
    return rows, "text"


def _saved_adapter_dir(root: pathlib.Path, name: str) -> pathlib.Path:
    """Where PEFT actually wrote an adapter saved under ``root`` (it nests non-default names)."""
    for candidate in (root / name, root):
        if (candidate / "adapter_config.json").exists():
            return candidate
    raise error("not_found", f"no adapter_config.json for {name!r} under {root}")


def _count_parameters(ref: str) -> int:
    """Parameter count from the config alone (meta device, no weights loaded)."""
    from accelerate import init_empty_weights
    from transformers import AutoConfig, AutoModelForCausalLM

    with init_empty_weights():
        model = AutoModelForCausalLM.from_config(AutoConfig.from_pretrained(ref))
    model.tie_weights()
    return int(model.num_parameters())


@expose
class SpotFineTuneService(BeckService):
    object_id = "pegasus.spot_finetune"
    tier = "gpu"
    requirements = ("torch", "transformers", "datasets", "peft", "trl", "accelerate")
    min_vram_gb = 4.0

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._jobs = JobRunner(max_concurrent=1)
        self._reset()

    def _reset(self) -> None:
        self._model = None
        self._tok = None
        self._base_ref: str | None = None
        self._base_name: str | None = None
        self._quantized = False
        self._is_peft = False
        self._active: str | None = None
        self._adapters: dict[str, str] = {}

    @staticmethod
    def _adapter_root() -> pathlib.Path:
        return paths.ensure_dir(env("SPOT_ADAPTER_DIR", "spot_adapters"))

    def _require_model(self) -> None:
        if self._model is None:
            raise error("no_model_loaded", "call load_base_model() first")

    # ---- base model ---------------------------------------------------------------------------
    @service_method(risk="write")
    def load_base_model(self, model: str, quantize_4bit: bool = False, dtype: str = "auto") -> dict:
        """Load (or replace) the warm base model; adapters from a previous base are dropped.

        dtype: "auto" (bf16 on CUDA when supported, else fp16; fp32 on CPU), "bfloat16", "float16" or "float32".
        Runs the memory preflight first and refuses 4-bit loading without CUDA.
        """
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        cuda = torch.cuda.is_available()
        if quantize_4bit and not cuda:
            raise error("needs_gpu", "4-bit QLoRA needs CUDA; load with quantize_4bit=False on CPU")
        ref = paths.model_ref(model)
        n = _count_parameters(ref)
        workload = "qlora_4bit" if quantize_4bit else ("lora_bf16" if cuda else "lora_fp32")
        check = pf.for_parameters(n, workload, need_cuda=quantize_4bit)
        if dtype == "auto":
            chosen = (torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16) if cuda else torch.float32
        elif dtype in ("bfloat16", "float16", "float32"):
            chosen = getattr(torch, dtype)
        else:
            raise error("bad_argument", "dtype must be auto, bfloat16, float16 or float32")
        kwargs: dict = {"dtype": chosen}
        if cuda:
            kwargs["device_map"] = "auto"
        if quantize_4bit:
            from transformers import BitsAndBytesConfig

            kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=chosen,
                bnb_4bit_use_double_quant=True)
        t0 = time.time()
        with self._lock:
            self.unload()
            tok = AutoTokenizer.from_pretrained(ref)
            if tok.pad_token is None:
                tok.pad_token = tok.eos_token
            tok.padding_side = "right"
            mdl = AutoModelForCausalLM.from_pretrained(ref, **kwargs)
            mdl.config.use_cache = True
            self._model, self._tok, self._base_ref, self._base_name = mdl, tok, ref, model
            self._quantized = bool(quantize_4bit)
        return {"base_model": model, "parameters": n, "quantize_4bit": bool(quantize_4bit), "dtype": str(chosen),
                "device": str(mdl.device), "preflight": check, "seconds": round(time.time() - t0, 3)}

    @service_method(risk="read")
    def status(self) -> dict:
        """Base model, active adapter and the adapters available for hot-swapping."""
        with self._lock:
            return {"base_model": self._base_name, "loaded": self._model is not None,
                    "quantize_4bit": self._quantized, "active_adapter": self._active,
                    "adapters": dict(self._adapters)}

    @service_method(risk="write")
    def unload(self) -> dict:
        """Free the base model and every adapter (saved adapter files stay on disk)."""
        with self._lock:
            had = self._model is not None
            self._reset()
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass
        return {"unloaded": had}

    # ---- training -----------------------------------------------------------------------------
    @service_method(risk="write")
    def spot_finetune(self, samples: list[dict], adapter_name: str = "live_default", max_steps: int = 15,
                      learning_rate: float = 2e-4, batch_size: int = 2, gradient_accumulation_steps: int = 1,
                      max_length: int = 1024, lora_r: int = 16, lora_alpha: int = 32, lora_dropout: float = 0.05,
                      target_modules: list[str] | None = None, _report: Callable | None = None) -> dict:
        """Train (or keep training) a named LoRA adapter on a few samples, save it and make it active.

        samples: [{"messages": [...]}, {"prompt": ..., "completion": ...} or {"text": ...}].
        """
        import torch
        from datasets import Dataset
        from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
        from transformers import TrainerCallback
        from trl import SFTConfig, SFTTrainer

        check_adapter_name(adapter_name)
        cuda = torch.cuda.is_available()
        t0 = time.time()
        with self._lock:
            self._require_model()
            rows, kind = format_samples(samples, self._tok)
            lora = LoraConfig(r=lora_r, lora_alpha=lora_alpha, lora_dropout=lora_dropout, bias="none",
                              task_type="CAUSAL_LM", target_modules=target_modules or LORA_TARGETS)
            if not self._is_peft:
                if self._quantized:
                    self._model = prepare_model_for_kbit_training(self._model)
                self._model = get_peft_model(self._model, lora, adapter_name=adapter_name)
                self._is_peft = True
            elif adapter_name not in self._model.peft_config:
                self._model.add_adapter(adapter_name, lora)
            self._model.set_adapter(adapter_name)
            self._model.config.use_cache = False
            root = self._adapter_root()
            bf16 = cuda and torch.cuda.is_bf16_supported()
            args = SFTConfig(
                output_dir=str(root / "_runs" / adapter_name), max_steps=max_steps, learning_rate=learning_rate,
                per_device_train_batch_size=max(1, min(batch_size, len(rows))),
                gradient_accumulation_steps=gradient_accumulation_steps, lr_scheduler_type="cosine",
                warmup_steps=max(1, round(0.1 * max_steps)), bf16=bf16, fp16=cuda and not bf16,
                optim="paged_adamw_8bit" if self._quantized else ("adamw_torch_fused" if cuda else "adamw_torch"),
                logging_steps=1, save_strategy="no", report_to="none", max_length=max_length,
                use_cpu=not cuda, **({"dataset_text_field": "text"} if kind == "text" else {}))

            class Progress(TrainerCallback):
                def on_log(self, a, state, control, logs=None, **kw):
                    if _report is not None and _report(step=state.global_step, max_steps=state.max_steps,
                                                       loss=(logs or {}).get("loss")):
                        control.should_training_stop = True
                    return control

            trainer = SFTTrainer(model=self._model, args=args, train_dataset=Dataset.from_list(rows),
                                 processing_class=self._tok, callbacks=[Progress()])
            result = trainer.train()
            self._model.save_pretrained(str(root), selected_adapters=[adapter_name])
            saved = _saved_adapter_dir(root, adapter_name)
            self._tok.save_pretrained(str(saved))
            self._adapters[adapter_name] = str(saved)
            self._active = adapter_name
            self._model.eval()
            self._model.config.use_cache = True
            del trainer
        gc.collect()
        return {"adapter_name": adapter_name, "adapter_dir": str(saved), "format": kind, "samples": len(rows),
                "steps": int(result.global_step), "train_loss": round(float(result.training_loss), 5),
                "active": True, "seconds": round(time.time() - t0, 3)}

    @service_method(risk="write")
    def start_spot_finetune_job(self, samples: list[dict], adapter_name: str = "live_default",
                                config: dict | None = None) -> dict:
        """spot_finetune() in the background; config takes the same keyword options. Poll job_status."""
        check_adapter_name(adapter_name)
        cfg = dict(config or {})
        unknown = set(cfg) - TRAIN_OPTIONS
        if unknown:
            raise error("bad_argument", f"unknown options {sorted(unknown)}; allowed: {sorted(TRAIN_OPTIONS)}")
        format_samples(samples, self._tok or _EosOnly())  # validate now, not inside the job
        return self._jobs.start(f"spot-{adapter_name}",
                                lambda report: self.spot_finetune(samples, adapter_name, _report=report, **cfg),
                                with_progress=True)

    @service_method(risk="read")
    def job_status(self, job_id: str) -> dict:
        return self._jobs.status(job_id)

    @service_method(risk="write")
    def cancel_job(self, job_id: str) -> dict:
        return self._jobs.cancel(job_id)

    # ---- adapters ------------------------------------------------------------------------------
    @service_method(risk="read")
    def list_adapters(self) -> dict:
        return {"base_model": self._base_name, "active_adapter": self._active, "adapters": dict(self._adapters)}

    @service_method(risk="write")
    def switch_adapter(self, adapter_name: str | None) -> dict:
        """Make an adapter active, or pass null to answer with the bare base model."""
        with self._lock:
            self._require_model()
            if adapter_name is None:
                self._active = None
            else:
                if adapter_name not in self._adapters:
                    raise error("unknown_adapter", f"{adapter_name!r}; loaded: {sorted(self._adapters)}")
                self._model.set_adapter(adapter_name)
                self._active = adapter_name
        return {"active_adapter": self._active}

    @service_method(risk="write")
    def load_saved_adapter(self, adapter_name: str, adapter_dir: str) -> dict:
        """Attach an adapter saved earlier (by this service or lora_sft) to the warm base model."""
        from peft import PeftModel

        check_adapter_name(adapter_name)
        src = paths.resolve(adapter_dir, must_exist=True)
        src = _saved_adapter_dir(src, adapter_name)
        with self._lock:
            self._require_model()
            if not self._is_peft:
                self._model = PeftModel.from_pretrained(self._model, str(src), adapter_name=adapter_name)
                self._is_peft = True
            else:
                self._model.load_adapter(str(src), adapter_name=adapter_name)
            self._model.set_adapter(adapter_name)
            self._model.eval()
            self._adapters[adapter_name] = str(src)
            self._active = adapter_name
        return {"adapter_name": adapter_name, "adapter_dir": str(src), "active": True}

    # ---- generation ---------------------------------------------------------------------------
    def _generate(self, prompt: str, use_adapter: str | None, max_new_tokens: int, temperature: float) -> str:
        import contextlib

        import torch

        model, tok = self._model, self._tok
        if use_adapter is not None:
            model.set_adapter(use_adapter)
            ctx = contextlib.nullcontext()
        elif self._is_peft:
            ctx = model.disable_adapter()
        else:
            ctx = contextlib.nullcontext()
        enc = tok(prompt, return_tensors="pt", return_token_type_ids=False).to(model.device)
        kwargs = {"max_new_tokens": max_new_tokens, "pad_token_id": tok.pad_token_id,
                  "do_sample": temperature > 0}
        if temperature > 0:
            kwargs["temperature"] = temperature
        with ctx, torch.no_grad():
            out = model.generate(**enc, **kwargs)
        if self._active is not None and use_adapter != self._active:
            model.set_adapter(self._active)
        return tok.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True)

    @service_method(risk="read")
    def generate(self, prompt: str, adapter_name: str | None = None, use_base_only: bool = False,
                 max_new_tokens: int = 128, temperature: float = 0.7) -> dict:
        """Complete a prompt with the active adapter, a named one, or (use_base_only) the bare base model."""
        t0 = time.time()
        with self._lock:
            self._require_model()
            if adapter_name is not None and adapter_name not in self._adapters:
                raise error("unknown_adapter", f"{adapter_name!r}; loaded: {sorted(self._adapters)}")
            use = None if use_base_only else (adapter_name or self._active)
            text = self._generate(prompt, use, max_new_tokens, temperature)
        return {"base_model": self._base_name, "adapter_used": use, "completion": text,
                "seconds": round(time.time() - t0, 3)}

    @service_method(risk="read")
    def compare(self, prompt: str, adapter_name: str | None = None, max_new_tokens: int = 64) -> dict:
        """A/B test: greedy completions from the bare base model and from an adapter, side by side."""
        with self._lock:
            self._require_model()
            use = adapter_name or self._active
            if use is None or use not in self._adapters:
                raise error("unknown_adapter", "no adapter to compare; train or load one first")
            base = self._generate(prompt, None, max_new_tokens, 0.0)
            tuned = self._generate(prompt, use, max_new_tokens, 0.0)
        return {"prompt": prompt, "adapter": use, "base": base, "adapter_completion": tuned,
                "changed": base != tuned}

    # ---- export -------------------------------------------------------------------------------
    @service_method(risk="write")
    def merge_and_export(self, adapter_name: str, output_dir: str, dtype: str = "float32") -> dict:
        """Bake an adapter into a standalone copy of the base weights (loaded fresh on CPU, not in VRAM)."""
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer

        with self._lock:
            if adapter_name not in self._adapters:
                raise error("unknown_adapter", f"{adapter_name!r}; loaded: {sorted(self._adapters)}")
            if not self._base_ref:
                raise error("no_model_loaded", "base model unknown")
            base_ref, adapter_dir = self._base_ref, self._adapters[adapter_name]
        if dtype not in ("bfloat16", "float16", "float32"):
            raise error("bad_argument", "dtype must be bfloat16, float16 or float32")
        t0 = time.time()
        base = AutoModelForCausalLM.from_pretrained(base_ref, dtype=getattr(torch, dtype))
        merged = PeftModel.from_pretrained(base, adapter_dir).merge_and_unload()
        out = paths.ensure_dir(output_dir)
        merged.save_pretrained(str(out))
        AutoTokenizer.from_pretrained(base_ref).save_pretrained(str(out))
        n = int(merged.num_parameters())
        del merged, base
        gc.collect()
        return {"adapter_name": adapter_name, "output_dir": str(out), "parameters": n, "dtype": dtype,
                "seconds": round(time.time() - t0, 3)}


class _EosOnly:
    """Stand-in tokenizer for validating samples before a model is loaded."""

    eos_token = ""
    chat_template = None
