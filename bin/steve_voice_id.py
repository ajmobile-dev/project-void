#!/usr/bin/env python3.12
"""
Who is speaking, and what did they say?  One WAV file in, {"name": ..., "speech": ...} out.

    from steve_voice_id import identify
    identify("clip.wav")            # {"name": "andy", "speech": "dim the lights please"}

    python bin/steve_voice_id.py clip.wav [more.wav ...]
    python bin/steve_voice_id.py --adapter voice_models/e2b-andy --speaker andy --scores clip.wav

How it works (one model in memory):
  - name:   the voice-ID LoRA adapter (voice_models/e2b-andy) scores the clip exactly as
            bin/eval_voice_model.py did: score = logp(speaker) - logp("unknown"), compared with the
            threshold tuned during evaluation (read from the adapter's metrics-test.json).
            Below the threshold -> "unknown".
  - speech: the Hugging Face transformers "any-to-any" pipeline transcribes the clip with the
            adapter switched OFF (the adapter was trained only to answer names).

The base model (google/gemma-4-e2b-it, ~10 GB) is downloaded from Hugging Face on first use (Gemma is
gated: log in once with `hf auth login`; on the hosts never export a token in a profile), or pass
--base <local folder>. On the hosts it comes from the HF cache on the /python volume (HF_HOME=/python/hf_repo).
Venv: /python/.venv-train on the GPU tier (shared with training), never /python/.venv.
A CUDA GPU with >= 12 GB free runs fp16; otherwise CPU in bfloat16 (~10 GB RAM, slower), or --dtype
float32 (~20 GB). --device cpu hides the GPU completely; --device cuda fails clearly if it doesn't fit.
Clips should be mono 16 kHz WAV, about 2-30 s; other rates are resampled.

Requirements: configs/voice_id_requirements.txt
"""

import argparse
import json
import os
import sys
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "custom_libs"))

# Must match the prompt the adapter was trained with (bin/build_voice_dataset.py --prompt default).
NAME_PROMPT = "Who is speaking in this audio? Answer with the speaker's name, or \"unknown\" if you don't recognize them."
SPEECH_PROMPT = "Transcribe this audio exactly as spoken. Output only the transcript."
UNKNOWN = "unknown"
DEFAULT_ADAPTER = REPO / "voice_models" / "e2b-andy"
DEBUG = os.environ.get("VOICE_ID_DEBUG", "") not in ("", "0")
_T0 = __import__("time").perf_counter()


def _rss_gb() -> float:
    try:  # Linux: resident memory of this process
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**30
    except Exception:
        return float("nan")


def dbg(msg: str) -> None:
    if DEBUG:
        import time
        print(f"[voice-id {time.perf_counter() - _T0:7.1f}s  rss {_rss_gb():5.1f} GB] {msg}", file=sys.stderr, flush=True)


def enable_debug() -> None:
    global DEBUG
    DEBUG = True
    try:
        from transformers.utils import logging as hf_logging
        hf_logging.set_verbosity_info()
    except Exception:
        pass


class VoiceID:
    def __init__(self, adapter=DEFAULT_ADAPTER, speaker="andy", base=None, threshold=None,
                 device=None, dtype=None, max_new_tokens=256):
        if device == "cpu" and "torch" not in sys.modules:
            # Hide the GPU before torch starts, so no library can move layers onto it.
            os.environ["CUDA_VISIBLE_DEVICES"] = ""
        import torch
        from peft import PeftModel
        from transformers import AutoProcessor, Gemma4ForConditionalGeneration, pipeline
        from voice_finetune import ATTN_IMPLEMENTATION, make_fp16_safe

        adapter = Path(adapter)
        cfg = json.loads((adapter / "adapter_config.json").read_text())
        self.base_id = base or cfg.get("base_model_name_or_path") or "google/gemma-4-e2b-it"
        self.speaker = speaker
        self.threshold = threshold if threshold is not None else self._saved_threshold(adapter)
        self.max_new_tokens = max_new_tokens

        device = self._pick_device(torch, device)
        if dtype is None:
            dtype = torch.float16 if device.startswith("cuda") else torch.bfloat16
        elif isinstance(dtype, str):
            dtype = getattr(torch, dtype)

        dbg(f"torch {torch.__version__}, cuda available: {torch.cuda.is_available()}, "
            f"CPU threads: {torch.get_num_threads()}, device: {device}, dtype: {dtype}")
        dbg(f"loading processor from {self.base_id}")
        self.processor = AutoProcessor.from_pretrained(self.base_id)
        self.processor.tokenizer.padding_side = "right"
        # On CPU, load without a device_map: PEFT's load_adapter treats a device_map containing "cpu" as
        # an offloaded model and re-dispatches it with device_map="auto", i.e. onto any GPU it can find
        # (peft 0.22.0 peft_model.py ~L1708). Without a device_map, from_pretrained loads on CPU.
        load_kwargs = {"device_map": {"": device}} if device.startswith("cuda") else {}
        dbg("loading base model (about 10 GB)")
        base_model = Gemma4ForConditionalGeneration.from_pretrained(
            self.base_id, dtype=dtype, attn_implementation=ATTN_IMPLEMENTATION, **load_kwargs)
        if dtype == torch.float16:
            make_fp16_safe(base_model)  # Gemma 4's audio mask overflows fp16 otherwise
        dbg(f"loading adapter {adapter}")
        self.model = PeftModel.from_pretrained(base_model, str(adapter), torch_device=device).eval()
        # The pipeline drives the underlying model; the LoRA layers live inside it and are
        # switched off for transcription with self.model.disable_adapter(). Without an hf_device_map,
        # pipeline() defaults to device 0 = cuda:0 (transformers 5.24 pipelines/base.py ~L835), so pass it.
        asr_model = self.model.get_base_model()
        asr_kwargs = {} if getattr(asr_model, "hf_device_map", None) else {"device": device}
        dbg("building the transcription pipeline")
        self.asr = pipeline("any-to-any", model=asr_model, processor=self.processor, **asr_kwargs)

        wanted = torch.device(device).type
        found = {p.device.type for p in self.model.parameters()}
        if found != {wanted}:
            raise RuntimeError(f"Weights ended up on {sorted(found)}, expected only {wanted}. "
                               f"Rerun with --device cpu to keep everything off the GPU.")
        dbg(f"ready: weights on {sorted(found)}, threshold {self.threshold}")
        print(f"[voice-id] {self.base_id} + {adapter.name} on {device} ({str(dtype).replace('torch.', '')})",
              file=sys.stderr)

    MIN_GPU_GB = 12  # E2B in fp16 is ~10.5 GB; smaller GPUs (e.g. a 2 GB laptop Quadro) fall back to CPU

    @classmethod
    def _pick_device(cls, torch, requested=None) -> str:
        """An explicit request is honored (or refused with a clear error); otherwise use the GPU only if it
        has MIN_GPU_GB free right now (other programs may be using it), else the CPU."""
        if requested is not None:
            req = torch.device(requested)
            if req.type == "cuda":
                if not torch.cuda.is_available():
                    raise SystemExit("--device cuda requested, but torch sees no CUDA GPU")
                free, total = torch.cuda.mem_get_info(req.index or 0)
                if free / 2**30 < cls.MIN_GPU_GB:
                    raise SystemExit(f"--device cuda requested, but the GPU has {free / 2**30:.1f} GB free of "
                                     f"{total / 2**30:.1f} GB; {cls.MIN_GPU_GB} GB needed. Use --device cpu.")
            return str(req)
        if torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info(0)
            if free / 2**30 >= cls.MIN_GPU_GB:
                return "cuda"
            print(f"[voice-id] GPU has {free / 2**30:.1f} GB free of {total / 2**30:.1f} GB "
                  f"(< {cls.MIN_GPU_GB} GB needed); using CPU", file=sys.stderr)
        return "cpu"

    @staticmethod
    def _saved_threshold(adapter: Path) -> float:
        m = adapter / "metrics-test.json"
        if m.exists():
            t = json.loads(m.read_text()).get("at_threshold", {}).get("threshold")
            if t is not None:
                return float(t)
        return 0.0

    def name_score(self, audio) -> float:
        """logp(speaker) - logp("unknown") for this clip, with the adapter on."""
        import torch
        from voice_finetune import prompt_and_full_text

        user = {"role": "user", "content": [{"type": "audio"}, {"type": "text", "text": NAME_PROMPT}]}
        def row(label):
            return {"label": label, "messages": [user, {"role": "assistant",
                                                       "content": [{"type": "text", "text": label}]}]}
        prompt, _ = prompt_and_full_text(self.processor, row(self.speaker))
        fulls = [prompt_and_full_text(self.processor, row(c))[1] for c in (self.speaker, UNKNOWN)]
        enc = self.processor(text=fulls, audio=[audio, audio], return_tensors="pt", padding=True)
        n_prompt = int(self.processor(text=[prompt], audio=[audio], return_tensors="pt")["attention_mask"].sum())
        dbg(f"name: scoring '{self.speaker}' vs '{UNKNOWN}', {enc['input_ids'].shape[1]} tokens per row "
            f"({n_prompt} prompt incl. audio)")
        keys = ("input_ids", "attention_mask", "input_features", "input_features_mask", "mm_token_type_ids")
        enc = {k: v.to(self.model.device) for k, v in enc.items() if k in keys}
        with torch.no_grad():
            logits = self.model(**enc).logits.float()
        logp = torch.log_softmax(logits[:, :-1], dim=-1)
        tok = logp.gather(-1, enc["input_ids"][:, 1:].unsqueeze(-1)).squeeze(-1)
        s = [float(tok[i, n_prompt - 1:int(enc["attention_mask"][i].sum()) - 1].sum()) for i in range(2)]
        dbg(f"name: logp({self.speaker})={s[0]:.3f}  logp({UNKNOWN})={s[1]:.3f}  score={s[0] - s[1]:.3f}  "
            f"threshold={self.threshold}")
        return s[0] - s[1]

    def transcribe(self, wav_path: str) -> str:
        messages = [{"role": "user", "content": [{"type": "audio", "path": str(wav_path)},
                                                 {"type": "text", "text": SPEECH_PROMPT}]}]
        with self.model.disable_adapter():
            gen = {}
            if DEBUG:
                from transformers import TextStreamer
                dbg(f"speech: generating up to {self.max_new_tokens} tokens (streamed below)")
                gen["streamer"] = TextStreamer(self.processor.tokenizer, skip_prompt=True, skip_special_tokens=True)
            out = self.asr(text=messages, max_new_tokens=self.max_new_tokens, return_full_text=False,
                           generate_kwargs=gen)
            dbg("speech: done")
        return out[0]["generated_text"].strip() if out else ""

    def __call__(self, wav_path, with_score=False) -> dict:
        from transformers.audio_utils import load_audio

        dbg(f"clip {wav_path}: loading audio")
        audio = load_audio(str(wav_path), sampling_rate=16000)
        dbg(f"clip: {len(audio) / 16000:.2f} s at 16 kHz")
        score = self.name_score(audio)
        result = {"name": self.speaker if score > self.threshold else UNKNOWN,
                  "speech": self.transcribe(wav_path)}
        if with_score:
            result.update(score=round(score, 3), threshold=self.threshold)
        return result


@lru_cache(maxsize=1)
def _default() -> VoiceID:
    return VoiceID()


def identify(wav_path) -> dict:
    """{"name": "<speaker>" or "unknown", "speech": "<transcript>"} for one WAV file.
    Loads the model on first call (default adapter voice_models/e2b-andy) and reuses it."""
    return _default()(wav_path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wav", nargs="+")
    ap.add_argument("--adapter", default=str(DEFAULT_ADAPTER))
    ap.add_argument("--speaker", default="andy", help="Name the adapter was trained to answer")
    ap.add_argument("--base", default=None, help="Base model id or local folder (default: from the adapter)")
    ap.add_argument("--threshold", type=float, default=None, help="Default: the adapter's tuned threshold")
    ap.add_argument("--device", default=None, help="cuda or cpu (default: cuda if it has >= 12 GB free, else cpu)")
    ap.add_argument("--dtype", default=None, choices=["float16", "bfloat16", "float32"])
    ap.add_argument("--scores", action="store_true", help="Also print the score and threshold")
    ap.add_argument("--debug", action="store_true",
                    help="Step timings, memory, token counts, log-probabilities, the transcript streamed as it's "
                         "generated, and transformers info logging (also VOICE_ID_DEBUG=1)")
    args = ap.parse_args()
    if args.debug:
        enable_debug()
    vid = VoiceID(args.adapter, args.speaker, args.base, args.threshold, args.device, args.dtype)
    for w in args.wav:
        print(json.dumps({"file": w, **vid(w, with_score=args.scores)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
