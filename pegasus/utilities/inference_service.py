"""InferenceService: text generation, chat and image description.

One service for the many near-identical inference scripts:

* local Hugging Face models (models/inference_model, rag_llama-3.2/_main,
  archived/_make_model/_inference_.py, oem_model_trainer/main,
  model_builder/inference.py, quantized_models/_main)
* the Hugging Face Inference API (inference_clients/inference_client.py,
  hf_inference_clients/main_1)
* Llama 3.2 Vision (llama_vision/_main, _main_2, _main_4, rag_llama-3.2/vsion.py)

Fixes carried over from the originals:

* quantized_models/_main built a 4-bit BitsAndBytesConfig and a stop-phrase
  StoppingCriteria but never passed either to the model: both are wired here
  (``load_in_4bit``, ``stop_phrase``).
* inference_client.py used ``sys.argv[1]`` as both max_tokens and context.
* llama_vision/_main_2 fetched the huggingface.co home page as an "image".

Models are cached per (model, quantization) so repeated calls do not reload.
The HF API token is read from the ``HF_TOKEN`` environment variable only.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import io
import os
import threading
import time

from pegasus.common import BeckService, expose, paths, service_method, unwrap_pyro_bytes

from . import prompt_templates

DEFAULT_TEXT_MODEL = os.environ.get("BECK_DEFAULT_TEXT_MODEL", "meta-llama/Llama-3.2-1B-Instruct")
DEFAULT_VISION_MODEL = os.environ.get("BECK_DEFAULT_VISION_MODEL", "meta-llama/Llama-3.2-11B-Vision-Instruct")


_model_ref = paths.model_ref


@expose
class InferenceService(BeckService):
    object_id = "pegasus.inference"
    tier = "gpu"

    def __init__(self) -> None:
        super().__init__()
        self._cache: dict = {}
        self._lock = threading.Lock()

    # ---- loading -------------------------------------------------------------
    def _load_causal_lm(self, model: str, load_in_4bit: bool):
        key = ("causal", model, load_in_4bit)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            ref = _model_ref(model)
            kwargs = {"dtype": torch.bfloat16 if torch.cuda.is_available() else torch.float32}
            if load_in_4bit:
                from transformers import BitsAndBytesConfig

                kwargs["quantization_config"] = BitsAndBytesConfig(
                    load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
                kwargs["device_map"] = "auto"
            tok = AutoTokenizer.from_pretrained(ref)
            mdl = AutoModelForCausalLM.from_pretrained(ref, **kwargs)
            if not load_in_4bit and torch.cuda.is_available():
                mdl = mdl.to("cuda")
            mdl.eval()
            self._cache[key] = (tok, mdl)
            return tok, mdl

    @staticmethod
    def _stopping(tokenizer, stop_phrase: str | None):
        if not stop_phrase:
            return None
        from transformers import StoppingCriteria, StoppingCriteriaList

        class StopOnPhrase(StoppingCriteria):  # from quantized_models/_main
            def __call__(self, input_ids, scores, **kwargs) -> bool:
                return tokenizer.decode(input_ids[0], skip_special_tokens=True).endswith(stop_phrase)

        return StoppingCriteriaList([StopOnPhrase()])

    # ---- text ----------------------------------------------------------------
    @service_method
    def generate(self, prompt: str, model: str = DEFAULT_TEXT_MODEL, max_new_tokens: int = 100,
                 temperature: float = 0.7, load_in_4bit: bool = False, stop_phrase: str | None = None) -> dict:
        """Raw completion from a local or Hub causal LM; returns only the new text."""
        import torch

        tok, mdl = self._load_causal_lm(model, load_in_4bit)
        enc = tok(prompt, return_tensors="pt").to(mdl.device)
        t0 = time.time()
        with torch.no_grad():
            out = mdl.generate(**enc, max_new_tokens=max_new_tokens, do_sample=temperature > 0,
                               temperature=temperature if temperature > 0 else None,
                               remove_invalid_values=True, stopping_criteria=self._stopping(tok, stop_phrase),
                               pad_token_id=tok.pad_token_id or tok.eos_token_id)
        new_tokens = out[0][enc["input_ids"].shape[1]:]
        text = tok.decode(new_tokens, skip_special_tokens=True)
        if stop_phrase and text.endswith(stop_phrase):
            text = text[: -len(stop_phrase)]
        return {"model": model, "text": text.strip(), "prompt_tokens": int(enc["input_ids"].shape[1]),
                "completion_tokens": int(new_tokens.shape[0]), "seconds": round(time.time() - t0, 3)}

    @service_method
    def chat(self, messages: list[dict], model: str = DEFAULT_TEXT_MODEL, max_new_tokens: int = 200,
             temperature: float = 0.2, backend: str = "local", load_in_4bit: bool = False) -> dict:
        """Chat completion. backend='local' (transformers) or 'hf_api' (HF Inference API)."""
        if backend == "hf_api":
            from huggingface_hub import InferenceClient

            client = InferenceClient(api_key=os.environ.get("HF_TOKEN"))
            resp = client.chat_completion(messages=messages, model=model, max_tokens=max_new_tokens,
                                          temperature=temperature)
            usage = getattr(resp, "usage", None)
            return {"model": model, "backend": backend, "text": resp.choices[0].message.content,
                    "prompt_tokens": getattr(usage, "prompt_tokens", None),
                    "completion_tokens": getattr(usage, "completion_tokens", None)}
        if backend != "local":
            raise ValueError("[bad_argument] backend must be 'local' or 'hf_api'")
        tok, _ = self._load_causal_lm(model, load_in_4bit)
        prompt = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        result = self.generate(prompt, model=model, max_new_tokens=max_new_tokens, temperature=temperature,
                               load_in_4bit=load_in_4bit)
        result["backend"] = backend
        return result

    @service_method
    def answer_with_context(self, question: str, context: str = "", **kwargs) -> dict:
        """Context-grounded Q&A (inference_client.py / inference-pipeline.py)."""
        return self.chat(prompt_templates.context_qa_messages(question, context), **kwargs)

    # ---- vision ----------------------------------------------------------------
    def _load_vision(self, model: str, load_in_4bit: bool):
        key = ("vision", model, load_in_4bit)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            import torch
            from transformers import AutoProcessor, MllamaForConditionalGeneration

            ref = _model_ref(model)
            kwargs = {"dtype": torch.bfloat16, "device_map": "auto"}
            if load_in_4bit:
                from transformers import BitsAndBytesConfig

                kwargs["quantization_config"] = BitsAndBytesConfig(
                    load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
            proc = AutoProcessor.from_pretrained(ref)
            mdl = MllamaForConditionalGeneration.from_pretrained(ref, **kwargs)
            self._cache[key] = (proc, mdl)
            return proc, mdl

    @service_method
    def describe_image(self, image, prompt: str = "Describe this image.", model: str = DEFAULT_VISION_MODEL,
                       max_new_tokens: int = 100, load_in_4bit: bool = False) -> dict:
        """Describe an image given as bytes (PNG/JPEG, raw or serpent-wrapped)."""
        from PIL import Image

        img = Image.open(io.BytesIO(unwrap_pyro_bytes(image))).convert("RGB")
        proc, mdl = self._load_vision(model, load_in_4bit)
        messages = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": prompt}]}]
        text_in = proc.apply_chat_template(messages, add_generation_prompt=True)
        inputs = proc(img, text_in, add_special_tokens=False, return_tensors="pt").to(mdl.device)
        import torch

        with torch.no_grad():  # no autograd graph for an 11B vision model's generation (Luther, 2026-11-27)
            out = mdl.generate(**inputs, max_new_tokens=max_new_tokens)
        text = proc.decode(out[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)
        return {"model": model, "text": text.strip()}

    @service_method
    def unload(self) -> dict:
        """Drop cached models and free GPU memory."""
        import gc

        n = len(self._cache)
        self._cache.clear()
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass
        return {"unloaded": n}
