"""ModelOpsService: local GGUF models, Hugging Face downloads, GGUF conversion/quantisation, Google AI keys.

Pegasus service 13 (Model operations). Consolidates bin/hf_download_to_core_models,
hf_model2guff, gemma-4.quantize.and.gguf, gemma-4-list.stats, gemma4_check_keys.py,
llama.model_id, _gguf_target_file.txt and custom_libs/gemma4_api_utils.py.

Fixed:
* hf_model2guff wrote to "/pyhon/downloaded_models" (typo) and converted from
  the wrong directory, so quantisation read a file that did not exist.
* gemma-4.quantize.and.gguf ignored subprocess failures and printed
  "success!" regardless; each step now checks its return code.
* gemma4_check_keys printed key validity; probe_google_key returns it, and
  never echoes the key.

Tools: llama.cpp's convert_hf_to_gguf.py (PEGASUS_LLAMA_CPP_DIR, default
/python/llama.cpp) and llama-quantize (PEGASUS_LLAMA_QUANTIZE or PATH).
Long steps run as background jobs.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from pegasus.common import BeckService, expose, paths, service_method
from pegasus.common.jobs import JobRunner

from .google_keys import GEMINI_KEY_VARS, google_key

QUANT_TYPES = ("Q2_K", "Q3_K_M", "Q4_0", "Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "F16", "BF16")


def _tool(env: str, default: str) -> str:
    path = os.environ.get(env) or shutil.which(default) or default
    if not (os.path.exists(path) or shutil.which(path)):
        raise FileNotFoundError(f"[missing_tool] {default} (set {env})")
    return path


def _check(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(f"[tool_failed] {os.path.basename(cmd[0])}: {proc.stderr.strip()[-400:]}")
    return proc.stdout


@expose
class ModelOpsService(BeckService):
    object_id = "pegasus.model_ops"
    tier = "gpu"

    def __init__(self) -> None:
        super().__init__()
        self._jobs = JobRunner(max_concurrent=1)

    @service_method
    def list_local_models(self, directory: str = "models", pattern: str = "*.gguf") -> list[dict]:
        """GGUF (or other) model files under a directory, with sizes."""
        root = paths.resolve(directory, must_exist=True)
        return [{"path": str(p), "name": p.name, "gib": round(p.stat().st_size / 1024 ** 3, 2)}
                for p in sorted(root.rglob(pattern)) if p.is_file()]

    @service_method
    def download(self, repo_id: str, output_dir: str | None = None, include: list[str] | None = None,
                 background: bool = True) -> dict:
        """Snapshot a Hugging Face repo (models or GGUF files) into the data root."""
        def run():
            from huggingface_hub import snapshot_download

            target = paths.ensure_dir(output_dir or f"downloaded_models/{repo_id.split('/')[-1]}")
            local = snapshot_download(repo_id, local_dir=str(target), allow_patterns=include,
                                      ignore_patterns=["*.msgpack", "*.h5"])
            return {"repo_id": repo_id, "output_dir": str(local)}
        return self._jobs.start("download", run) if background else run()

    @service_method
    def to_gguf(self, model_dir: str, quant_types: list[str] | None = None, output_dir: str | None = None,
                background: bool = True) -> dict:
        """Convert a Hugging Face model directory to GGUF F16, then quantise (default Q8_0 and Q4_K_M)."""
        quants = [q.upper() for q in (quant_types or ["Q8_0", "Q4_K_M"])]
        bad = [q for q in quants if q not in QUANT_TYPES]
        if bad:
            raise ValueError(f"[bad_argument] unknown quant types {bad}; choose from {QUANT_TYPES}")
        src = paths.resolve(model_dir, must_exist=True)

        def run():
            convert = os.path.join(os.environ.get("PEGASUS_LLAMA_CPP_DIR", "/python/llama.cpp"),
                                   "convert_hf_to_gguf.py")
            if not os.path.exists(convert):
                raise FileNotFoundError(f"[missing_tool] {convert} (set PEGASUS_LLAMA_CPP_DIR)")
            quantize = _tool("PEGASUS_LLAMA_QUANTIZE", "llama-quantize")
            out = paths.ensure_dir(output_dir or f"quantized_models/{src.name}")
            f16 = out / f"{src.name}-F16.gguf"
            _check([sys.executable, convert, str(src), "--outfile", str(f16), "--outtype", "f16"])
            files = [str(f16)]
            for q in quants:
                if q in ("F16", "BF16"):
                    continue
                target = out / f"{src.name}-{q}.gguf"
                _check([quantize, str(f16), str(target), q])
                files.append(str(target))
            return {"model_dir": str(src), "files": files}
        return self._jobs.start("to_gguf", run) if background else run()

    @service_method
    def job_status(self, job_id: str) -> dict:
        return self._jobs.status(job_id)

    @service_method
    def google_models(self) -> list[dict]:
        """Gemini/Gemma models the configured key can list, with token limits and actions."""
        from google import genai

        client = genai.Client(api_key=google_key(GEMINI_KEY_VARS))
        out = []
        for m in client.models.list():
            out.append({"model_id": (m.name or "").removeprefix("models/"),
                        "input_limit": m.input_token_limit or 0, "output_limit": m.output_token_limit or 0,
                        "actions": list(getattr(m, "supported_actions", None) or [])})
        return out

    @service_method
    def probe_google_key(self, models: list[str] | None = None, timeout_s: float = 5.0) -> dict:
        """Is the key valid, and which of the given models (default: a few Gemma/Gemini) can it call?"""
        from google import genai
        from google.genai import types
        from google.genai.errors import APIError

        client = genai.Client(api_key=google_key(GEMINI_KEY_VARS),
                              http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))
        try:
            available = {(m.name or "").removeprefix("models/") for m in client.models.list()}
        except APIError as exc:
            return {"key_valid": False, "error": f"{exc.code}: {exc.message}"}
        results = {}
        for model in models or ["gemma-4-31b-it", "gemma-4-26b-a4b-it", "gemini-2.5-flash"]:
            if model not in available:
                results[model] = "not_listed"
                continue
            try:
                client.models.generate_content(model=model, contents="ok",
                                               config=types.GenerateContentConfig(max_output_tokens=1))
                results[model] = "ok"
            except APIError as exc:
                msg = (exc.message or "").lower()
                results[model] = "no_quota" if exc.code == 429 and ("limit: 0" in msg or "free_tier" in msg) \
                    else "rate_limited" if exc.code == 429 else f"error_{exc.code}"
        return {"key_valid": True, "listed_models": len(available), "models": results}
