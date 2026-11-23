#!/usr/bin/env python3
"""
Gemma-4 Multimodal Pyro5 Inference Server
Exclusively tuned for AWS EC2 g4dn.12xlarge (with Co-Located LivePortrait):
- GPUs 0, 1, 2: 3x NVIDIA Tesla T4 Turing (48 GB Combined VRAM for Gemma-4)
- GPU 3: 1x NVIDIA Tesla T4 Turing (16 GB VRAM Reserved for LivePortrait)
- CPU: Intel(R) Xeon(R) Cascade Lake (24 Physical Cores / 48 vCPUs across 2 NUMA nodes; pinned to 12 cores on Socket 0)
- RAM: 192 GB DDR4
Supports Gemma-4 models (E2B through 31B) + Dynamic /python/ai_function_lib Tooling.
"""

import argparse
import atexit
import base64
import contextlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import faulthandler
import hashlib
import importlib.util
import inspect
from io import BytesIO
import json
import os
from pathlib import Path
import random
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
from typing import Any, Generator, get_type_hints

from _shell import mkdir

# --- AWS g4dn.12xlarge (2x Intel Xeon Cascade Lake + 4x NVIDIA Tesla T4) ENV TUNING ---
def detect_xeon_physical_cores() -> int:
    """Detect physical cores on Linux x86_64 (24 physical cores / 48 threads across 2 sockets on g4dn.12xlarge)."""
    try:
        out = subprocess.check_output(
            ["lscpu", "-p=CORE"], text=True
        ).splitlines()
        cores = {line.strip() for line in out if not line.startswith("#") and line.strip()}
        if cores:
            return len(cores)
    except Exception:
        pass
    logical = os.cpu_count() or 48
    return max(1, logical // 2)


# Cap to 1 NUMA socket (12 physical cores / 24 threads) to prevent cross-socket cache thrashing
# and leave Socket 1 completely free for LivePortrait / video encoding pipelines.
PHYSICAL_CORES_INT: int = min(detect_xeon_physical_cores(), 12)
LOGICAL_CORES_INT: int = min(os.cpu_count() or 48, 24)
PHYSICAL_CORES_STR: str = str(PHYSICAL_CORES_INT)

# Pin OpenMP / MKL to physical Xeon cores and lock CUDA to PCI bus order before loading C/C++ libs
os.environ["OMP_NUM_THREADS"] = PHYSICAL_CORES_STR
os.environ["MKL_NUM_THREADS"] = PHYSICAL_CORES_STR
os.environ["OMP_PROC_BIND"] = "close"
os.environ["OMP_PLACES"] = "cores"
os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
# Expose GPUs 0, 1, 2 (48 GB combined VRAM) to Gemma-4; reserve GPU 3 (16 GB VRAM) for LivePortrait.
# (Override via environment variable CUDA_VISIBLE_DEVICES="0,1,2,3" if using all 4 GPUs for 31B).
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "0,1,2")

import colorama
import numpy
from PIL import Image
import Pyro5.api
import soundfile
from llama_cpp import Llama
from llama_cpp.llama_chat_format import Gemma4ChatHandler

# Safe import for KV Cache quantization constants (ABI values in ggml.h: F16 = 1, Q8_0 = 8)
try:
    from llama_cpp.llama_cpp import GGML_TYPE_F16, GGML_TYPE_Q8_0
except ImportError:
    GGML_TYPE_F16 = 1
    GGML_TYPE_Q8_0 = 8

Pyro5.config.DETAILED_TRACEBACK = True
faulthandler.enable()

try:
    parser = argparse.ArgumentParser(
        description="Gemma-4 CUDA Inference Server for AWS g4dn.12xlarge (4x NVIDIA Tesla T4)"
    )

    parser.add_argument(
        "-c", "--config_json_filepath", type=str, required=True, help="/path/to/config.json"
    )
    parser.add_argument( "-afl","--ai_function_lib",type=str, required=False, default="/python/ai_function_lib", help="/path/to/python/scripts/dir")
    parser.add_argument("-d", "--verbose", action="store_true")
    parser.add_argument("-use_cache", "--use_cache", action="store_true")
    parser.add_argument(
        "-ctx", "--override_ctx", type=int, required=False, default=0, help="context size"
    )

    parser.add_argument(
        "--img",
        required=True,
        help="Flag path to the avatar face image (.png/.jpg)",
    )
    parser.add_argument(
        "-mxt",
        "--max_new_tokens",
        type=int,
        required=False,
        default=50,
        help="max_new_tokens (default 50)",
    )
    args = parser.parse_args()
    mkdir(args.ai_function_lib)
except Exception as e:
    print(f"error parsing arguments: {e}", file=sys.stderr)
    sys.exit(1)

MAX_N_CTX_SIZE: int = 128_000
_init_time = time.time()
_ACTIVE_SERVER_INSTANCE: Optional["Gemma4Server"] = None


def _cleanup_active_server():
    global _ACTIVE_SERVER_INSTANCE
    if _ACTIVE_SERVER_INSTANCE is not None:
        try:
            _ACTIVE_SERVER_INSTANCE.close()
        except Exception:
            pass


atexit.register(_cleanup_active_server)


def force_terminate_hook(exctype, value, tb):
    print("--- CRITICAL EXCEPTION: FORCING TERMINATION ---", file=sys.stderr)
    traceback.print_exception(exctype, value, tb)
    _cleanup_active_server()
    os._exit(1)


sys.excepthook = force_terminate_hook


def handle_exit(sig, frame):
    print(f"signal {sig} received. Terminating.")
    _cleanup_active_server()
    os._exit(0)


signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
signal.signal(signal.SIGQUIT, handle_exit)


def getruntime_min_sec(start) -> tuple[int, int]:
    return divmod((time.time() - start), 60)


def getTotalRuntime(start, _message=None) -> str:
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message:
        return f"{_message} completed in {int(minutes)} minutes, {seconds:.2f} seconds"
    return f"{int(minutes)} minutes and {seconds:.2f} seconds"


def printTotalRuntime(start, _message=None):
    print(getTotalRuntime(start, _message))


def print_runtime(start, _message):
    runtime_str = (
        colorama.Style.BRIGHT
        + colorama.Fore.LIGHTGREEN_EX
        + f"completed in {getTotalRuntime(start)}"
        + colorama.Style.RESET_ALL
    )
    print(_message, runtime_str)


@contextmanager
def silence_annoying_logging():
    devnull = os.open(os.devnull, os.O_WRONLY)
    old_stderr = os.dup(sys.stderr.fileno())
    os.dup2(devnull, sys.stderr.fileno())
    os.close(devnull)
    try:
        yield
    finally:
        os.dup2(old_stderr, sys.stderr.fileno())
        os.close(old_stderr)


def clear_console():
    os.system("clear")


def llm_timestamp(text: str) -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')} {text}"


def unwrap_pyro_bytes(payload: Any) -> bytes:
    """Fast helper to unwrap Pyro5/Serpent base64 dictionaries into raw bytes in-memory."""
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    if isinstance(payload, dict):
        if "data" in payload:
            data = payload["data"]
            return base64.b64decode(data) if isinstance(data, str) else bytes(data)
        import serpent

        return serpent.tobytes(payload)
    import serpent

    return serpent.tobytes(payload)


def pcm16_wav_bytes_in_memory(audio_array: numpy.ndarray, sample_rate: int) -> bytes:
    """Zero-dependency, ultra-fast in-memory PCM_16 WAV encoder using Python struct."""
    arr = numpy.asarray(audio_array)
    if arr.ndim > 1 and arr.shape[0] < arr.shape[1]:
        arr = arr.T
    channels = 1 if arr.ndim == 1 else arr.shape[1]

    # Convert float [-1.0, 1.0] or integer arrays cleanly to int16
    if numpy.issubdtype(arr.dtype, numpy.floating):
        arr = numpy.clip(arr, -1.0, 1.0)
        pcm16 = (arr * 32767.0).astype(numpy.int16)
    else:
        pcm16 = arr.astype(numpy.int16, copy=False)

    raw_pcm = pcm16.tobytes()
    data_size = len(raw_pcm)
    byte_rate = sample_rate * channels * 2
    block_align = channels * 2

    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,            # PCM chunk size
        1,             # AudioFormat = 1 (PCM)
        channels,
        sample_rate,
        byte_rate,
        block_align,
        16,            # BitsPerSample = 16
        b"data",
        data_size,
    )
    return header + raw_pcm


@dataclass
class TokenBudgetConfig:
    """Dedicated token budgets per pane (supports 65k, 91k, and 128k n_ctx ceilings)."""
    max_n_ctx: int = 91_000
    system_budget: int = 1_500
    context_bank_budget: int = 40_000       # 'M' key uploaded code/files ceiling
    vision_frame_budget: int = 4_000        # 'V' key historical camera frame ceiling
    max_active_vision_frames: int = 3       # Keep only 1-3 recent frames in past turns
    vision_ttl_seconds: float = 45.0        # Strip historical frames older than TTL (0 = off)
    estimated_tokens_per_image: int = 1024  # Conservative estimate per multimodal block
    jinja_turn_overhead: int = 14           # <start_of_turn>user\n ... <end_of_turn>\n
    safety_margin: int = 512                # Headroom to prevent KV / n_ctx boundary crashes


@dataclass
class ContextBankItem:
    """Represents a file or code snippet uploaded into the Context Bank ('M' key)."""
    filename: str
    content: str
    token_count: int
    added_at: float = field(default_factory=time.time)


class MediaServer:
    _tmp_media_dir = "/tmp/_tmp_media_dir"

    @staticmethod
    def process_incomming_wav(audio_payload, sample_rate) -> str:
        raw_bytes = unwrap_pyro_bytes(audio_payload["bytes"])
        dtype = audio_payload["dtype"]
        shape = audio_payload["shape"]
        audio_array = numpy.frombuffer(raw_bytes, dtype=dtype).reshape(shape)
        return MediaServer.save_wav(audio_array, sample_rate)

    @staticmethod
    def save_wav(audio_array: numpy.ndarray, sample_rate) -> str:
        if audio_array.ndim > 1:
            audio_array = audio_array.T
        Path(MediaServer._tmp_media_dir).mkdir(parents=True, exist_ok=True)
        seed_string: str = str((time.time() * random.randint(1, 10))).replace(".", "-")
        output_filename = f"{MediaServer._tmp_media_dir}/user_input-{seed_string}.wav"
        soundfile.write(output_filename, audio_array, sample_rate)
        return output_filename

    @staticmethod
    def get_num_channels(audio_array: numpy.ndarray) -> int:
        if audio_array.ndim == 1:
            return 1
        elif audio_array.ndim == 2:
            return min(audio_array.shape)
        raise ValueError(f"Unexpected audio array dimensions: {audio_array.ndim}")


@Pyro5.api.expose
class Gemma4Server:
    TARGET_STOPS = [
        "User:",
        "<turn>",
        "</turn>",
        "<|turn|>",
        "<start_of_turn>",
        "<end_of_turn|>",
        "<end_of_turn>",
    ]

    @staticmethod
    def system_instruction(instructions) -> list[dict]:
        instructions = (
            json.dumps(instructions, indent=2)
            if isinstance(instructions, dict)
            else instructions
        )
        return [{"role": "developer", "content": instructions}]

    @staticmethod
    def user_message(prompt) -> dict:
        return {"role": "user", "content": prompt}

    @staticmethod
    def basic_message(instructions, prompt) -> list[dict]:
        return [
            {"role": "developer", "content": instructions},
            {"role": "user", "content": prompt},
        ]

    @staticmethod
    def get_text_content(response):
        return str(response["choices"][0]["message"]["content"]).strip()

    def __init__(
        self,
        gguf_file: str,
        mmproj_file: str = None,
        verbose: bool = False,
        threads: int = PHYSICAL_CORES_INT,
        override_ctx: int = args.override_ctx,
    ):
        global _ACTIVE_SERVER_INSTANCE
        self.gguf_file = gguf_file
        self.mmproj_file = mmproj_file
        self.media = MediaServer()
        self.verbose = verbose
        # RLock allows nested tokenization + budgeting + inference calls on the same thread safely
        self.inference_lock = threading.RLock()
        self._model_closed = False

        # Tuned for AWS g4dn.12xlarge (3x/4x NVIDIA Tesla T4 Turing sm_75 / Xeon Cascade Lake Socket 0)
        self.device = "cuda"
        self.threads = (
            int(threads)
            if threads and 0 < int(threads) <= LOGICAL_CORES_INT
            else PHYSICAL_CORES_INT
        )
        self.batch_threads = LOGICAL_CORES_INT

        if self.mmproj_file:
            self.chat_handler = Gemma4ChatHandler(
                clip_model_path=self.mmproj_file,
                verbose=self.verbose,
            )
        else:
            self.chat_handler = None

        # --- NVIDIA TESLA T4 TURING (g4dn.12xlarge Multi-GPU) PARAMETER PROFILE ---
        target_gpu_layers = -1          # Offload 100% of transformer & projector layers across visible T4 GPUs
        use_mmap_flag = True            # Fast page-cache backed loading from 192 GB DDR4 host RAM into VRAM
        target_n_batch = 1024           # T4-safe prompt & multimodal evaluation batch size (avoids 16GB VRAM spikes)
        target_n_ubatch = 512           # T4-safe physical microbatch for dense CUDA prefill
        kv_cache_type = GGML_TYPE_Q8_0  # Q8_0 halves KV cache VRAM across 16GB T4s with negligible quality loss
        kv_label = "Q8_0"

        visible_devs = [
            d.strip()
            for d in os.environ.get("CUDA_VISIBLE_DEVICES", "0,1,2").split(",")
            if d.strip()
        ]
        num_visible_gpus = len(visible_devs)

        model_lower = Path(self.gguf_file).name.lower()
        if any(tag in model_lower for tag in ("31b", "27b", "26b")):
            target_n_ctx = 32768
            profile_tier = f"Gemma-4-26B/27B/31B ({num_visible_gpus}x T4)"
        elif any(tag in model_lower for tag in ("12b", "9b")):
            target_n_ctx = 32768
            profile_tier = f"Gemma-4-9B/12B ({num_visible_gpus}x T4)"
        else:
            # E2B / E4B models easily fit 64k context across 3x T4 (48 GB VRAM)
            target_n_ctx = 65536
            profile_tier = f"Gemma-4-E2B/E4B ({num_visible_gpus}x T4)"

        if override_ctx > 0:
            target_n_ctx = min(override_ctx, MAX_N_CTX_SIZE)

        # Configure tensor_split dynamically based on visible T4 GPUs
        # Keeps GPU 0 slightly lighter to reserve headroom for the multimodal projector (mmproj) & compute buffers
        if num_visible_gpus == 3:
            # Topology A (Default): GPUs 0, 1, 2 (48 GB) for Gemma-4; GPU 3 (16 GB) isolated for LivePortrait
            tensor_split = [0.30, 0.35, 0.35]
            split_mode = 1  # LLAMA_SPLIT_MODE_LAYER
        elif num_visible_gpus >= 4:
            # Topology B: All 4 GPUs exposed; if running 31B, keep GPU 3 light for LivePortrait co-location
            if any(tag in model_lower for tag in ("31b", "27b", "26b")):
                tensor_split = [0.26, 0.30, 0.30, 0.14]
            else:
                tensor_split = [0.25, 0.25, 0.25, 0.25]
            split_mode = 1  # LLAMA_SPLIT_MODE_LAYER
        elif num_visible_gpus == 2:
            tensor_split = [0.45, 0.55]
            split_mode = 1
        else:
            tensor_split = None
            split_mode = 0

        print(
            f"[CUDA TURING T4 PROFILE] g4dn.12xlarge ({num_visible_gpus}x Tesla T4 Active: GPUs {','.join(visible_devs)}) -> "
            f"{profile_tier} selected (ctx={target_n_ctx}, Xeon Threads={self.threads}/{self.batch_threads}, "
            f"{kv_label} KV Cache, tensor_split={tensor_split})."
        )

        print(
            f"[SUCCESS] Backend: {self.device.upper()} | Threads: {self.threads} (Batch: {self.batch_threads}) | "
            f"GPU Layers: {target_gpu_layers} | Context: {target_n_ctx} | Batch: {target_n_batch}/{target_n_ubatch} | mmap: {use_mmap_flag}"
        )

        params: dict = {
            "model_path": self.gguf_file,
            "chat_handler": self.chat_handler,
            "n_threads": self.threads,
            "n_threads_batch": self.batch_threads,
            "verbose": self.verbose,
            "n_gpu_layers": target_gpu_layers,
            "main_gpu": 0,
            "split_mode": split_mode,
            "tensor_split": tensor_split,
            "offload_kqv": True,
            "use_mmap": use_mmap_flag,
            "use_mlock": False,
            "flash_attn": True,
            "type_k": kv_cache_type,
            "type_v": kv_cache_type,
            "n_ctx": target_n_ctx,
            "n_batch": target_n_batch,
            "n_ubatch": target_n_ubatch,
            "chat_template_kwargs": {
                "enable_thinking": False,
                "preserved_thinking": True,
            },
        }

        print(f"Initializing Llama(**params) on NVIDIA {self.device.upper()} ({num_visible_gpus}x Tesla T4 Turing)...")
        self.model = Llama(**params)
        print("Model initialization complete.")

        # Initialize Token Budget & Context Bank state
        self.budget = TokenBudgetConfig(max_n_ctx=min(target_n_ctx, 91_000) if override_ctx == 0 else target_n_ctx)
        self._token_cache: dict[str, int] = {}
        self._context_bank: dict[str, ContextBankItem] = {}
        _ACTIVE_SERVER_INSTANCE = self

    # =========================================================================
    # TOKEN MANAGEMENT, EPHEMERAL VISION PRUNER, & CONTEXT BANK ('M' & 'V' KEYS)
    # =========================================================================

    def configure_token_budget(
        self,
        max_n_ctx: Optional[int] = None,
        context_bank_budget: Optional[int] = None,
        vision_frame_budget: Optional[int] = None,
        max_active_vision_frames: Optional[int] = None,
        vision_ttl_seconds: Optional[float] = None,
        safety_margin: Optional[int] = None,
    ) -> dict[str, Any]:
        """Pyro5 endpoint to dynamically tune token budgets at runtime."""
        if max_n_ctx is not None and max_n_ctx > 0:
            self.budget.max_n_ctx = min(int(max_n_ctx), self.target_n_ctx)
        if context_bank_budget is not None and context_bank_budget >= 0:
            self.budget.context_bank_budget = int(context_bank_budget)
        if vision_frame_budget is not None and vision_frame_budget >= 0:
            self.budget.vision_frame_budget = int(vision_frame_budget)
        if max_active_vision_frames is not None and max_active_vision_frames >= 0:
            self.budget.max_active_vision_frames = int(max_active_vision_frames)
        if vision_ttl_seconds is not None and vision_ttl_seconds >= 0:
            self.budget.vision_ttl_seconds = float(vision_ttl_seconds)
        if safety_margin is not None and safety_margin >= 64:
            self.budget.safety_margin = int(safety_margin)

        return {
            "effective_n_ctx": self.get_effective_n_ctx(),
            "context_bank_budget": self.budget.context_bank_budget,
            "vision_frame_budget": self.budget.vision_frame_budget,
            "max_active_vision_frames": self.budget.max_active_vision_frames,
            "vision_ttl_seconds": self.budget.vision_ttl_seconds,
            "safety_margin": self.budget.safety_margin,
        }

    def get_effective_n_ctx(self) -> int:
        """Returns the active context ceiling bounded by actual Llama n_ctx() and budget.max_n_ctx."""
        model_ctx = getattr(self, "target_n_ctx", 65536)
        if hasattr(self, "model") and self.model is not None and hasattr(self.model, "n_ctx"):
            try:
                raw_ctx = int(self.model.n_ctx())
                if raw_ctx > 0:
                    model_ctx = raw_ctx
            except Exception:
                pass
        return min(model_ctx, self.budget.max_n_ctx)

    def count_text_tokens(self, text: str, add_bos: bool = False) -> int:
        """
        Exact SentencePiece token count via `self.model.tokenize()` with SHA-256 caching
        so completed turns and system prompts are never re-tokenized from scratch.
        """
        if not text:
            return 0

        cache_key = hashlib.sha256(f"{int(add_bos)}:{text}".encode("utf-8")).hexdigest()
        cached = self._token_cache.get(cache_key)
        if cached is not None:
            return cached

        if hasattr(self, "model") and self.model is not None:
            with self.inference_lock:
                tokens = self.model.tokenize(text.encode("utf-8"), add_bos=add_bos)
                count = len(tokens)
        else:
            count = max(1, len(text) // 4)

        if len(self._token_cache) > 4096:
            self._token_cache.clear()
        self._token_cache[cache_key] = count
        return count

    @staticmethod
    def _message_has_image(message: dict[str, Any]) -> bool:
        content = message.get("content")
        if not isinstance(content, list):
            return False
        return any(isinstance(p, dict) and p.get("type") == "image_url" for p in content)

    def count_message_tokens(self, message: dict[str, Any]) -> int:
        """
        Calculates exact tokens for a single chat message (including Gemma 4 Jinja
        turn overhead and any active multimodal `image_url` blocks).
        """
        if "_cached_tokens" in message and not self._message_has_image(message):
            return int(message["_cached_tokens"])

        total = self.budget.jinja_turn_overhead
        content = message.get("content", "")

        if isinstance(content, str):
            total += self.count_text_tokens(content, add_bos=False)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                p_type = part.get("type")
                if p_type == "text":
                    total += self.count_text_tokens(part.get("text", ""), add_bos=False)
                elif p_type == "image_url":
                    total += self.budget.estimated_tokens_per_image
        else:
            total += self.count_text_tokens(json.dumps(content, default=str), add_bos=False)

        if not self._message_has_image(message):
            message["_cached_tokens"] = total
        return total

    # --- Context Bank ('M' key) Pyro5 Endpoints ---

    def add_to_context_bank(self, filename: str, content: str) -> dict[str, Any]:
        """
        Measures an uploaded file via `self.model.tokenize()` immediately on upload
        and enforces the 40,000-token Context Bank ceiling.
        """
        formatted = f"--- FILE: {filename} ---\n{content}\n--- END FILE: {filename} ---\n"
        file_tokens = self.count_text_tokens(formatted, add_bos=False)

        current_bank_tokens = sum(
            item.token_count for k, item in self._context_bank.items() if k != filename
        )

        if current_bank_tokens + file_tokens > self.budget.context_bank_budget:
            remaining = max(0, self.budget.context_bank_budget - current_bank_tokens)
            return {
                "accepted": False,
                "filename": filename,
                "file_tokens": file_tokens,
                "total_bank_tokens": current_bank_tokens,
                "budget": self.budget.context_bank_budget,
                "message": (
                    f"Rejected '{filename}' ({file_tokens:,} tokens): exceeds remaining "
                    f"Context Bank budget ({remaining:,} / {self.budget.context_bank_budget:,} tokens)."
                ),
            }

        self._context_bank[filename] = ContextBankItem(
            filename=filename,
            content=formatted,
            token_count=file_tokens,
        )
        new_total = current_bank_tokens + file_tokens
        return {
            "accepted": True,
            "filename": filename,
            "file_tokens": file_tokens,
            "total_bank_tokens": new_total,
            "budget": self.budget.context_bank_budget,
            "message": (
                f"Loaded '{filename}' ({file_tokens:,} tokens). "
                f"Context Bank: {new_total:,} / {self.budget.context_bank_budget:,} tokens."
            ),
        }

    def remove_from_context_bank(self, filename: str) -> bool:
        return self._context_bank.pop(filename, None) is not None

    def clear_context_bank(self) -> dict[str, Any]:
        self._context_bank.clear()
        return {"cleared": True, "total_bank_tokens": 0}

    def get_context_bank_status(self) -> dict[str, Any]:
        total = sum(item.token_count for item in self._context_bank.values())
        return {
            "files": {k: v.token_count for k, v in self._context_bank.items()},
            "total_bank_tokens": total,
            "budget": self.budget.context_bank_budget,
            "remaining_tokens": max(0, self.budget.context_bank_budget - total),
        }

    def _get_context_bank_block(self) -> tuple[str, int]:
        if not self._context_bank:
            return "", 0
        header = "[CONTEXT BANK - ACTIVE UPLOADED FILES]\n"
        body = "\n".join(item.content for item in self._context_bank.values())
        footer = "\n[END CONTEXT BANK]"
        full_text = f"{header}{body}{footer}"
        total_tokens = (
            sum(item.token_count for item in self._context_bank.values())
            + self.count_text_tokens(header + footer, add_bos=False)
        )
        return full_text, total_tokens

    # --- Ephemeral Vision Frame Pruner ('V' Key) ---

    def prune_ephemeral_vision_frames(
        self,
        messages: list[dict[str, Any]],
        now: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        """
        Walks messages from newest to oldest:
        - Always preserves all multimodal blocks in the active trailing turn (`idx == len(messages) - 1`).
        - Across historical turns, keeps only up to `max_active_vision_frames` (1-3 frames)
          within `vision_ttl_seconds` and `vision_frame_budget`.
        - Strips older base64 `image_url` blocks from past turns while keeping Scarlett's
          assistant text summaries and user text prompts intact.
        """
        if not messages:
            return []

        now = now or time.time()
        kept_historical_frames = 0
        used_vision_tokens = 0
        last_idx = len(messages) - 1
        pruned_messages: list[dict[str, Any]] = [None] * len(messages)  # type: ignore

        for idx in range(last_idx, -1, -1):
            msg = messages[idx]
            content = msg.get("content")

            # Always preserve the active trailing turn's multimodal content intact
            if idx == last_idx or not isinstance(content, list) or not self._message_has_image(msg):
                pruned_messages[idx] = dict(msg)
                continue

            msg_ts = msg.get("_timestamp")
            is_expired = (
                self.budget.vision_ttl_seconds > 0
                and msg_ts is not None
                and (now - float(msg_ts)) > self.budget.vision_ttl_seconds
            )

            new_parts: list[dict[str, Any]] = []
            for part in reversed(content):
                if isinstance(part, dict) and part.get("type") == "image_url":
                    can_keep = (
                        not is_expired
                        and kept_historical_frames < self.budget.max_active_vision_frames
                        and (used_vision_tokens + self.budget.estimated_tokens_per_image)
                        <= self.budget.vision_frame_budget
                    )
                    if can_keep:
                        new_parts.append(part)
                        kept_historical_frames += 1
                        used_vision_tokens += self.budget.estimated_tokens_per_image
                else:
                    new_parts.append(part)

            new_parts.reverse()
            msg_copy = dict(msg)

            has_remaining_images = any(
                isinstance(p, dict) and p.get("type") == "image_url" for p in new_parts
            )
            if not has_remaining_images:
                text_fragments = [
                    p.get("text", "")
                    for p in new_parts
                    if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
                ]
                collapsed_text = "\n".join(text_fragments).strip()
                msg_copy["content"] = collapsed_text or "[ephemeral camera frame pruned]"
                msg_copy.pop("_cached_tokens", None)
            else:
                msg_copy["content"] = new_parts

            pruned_messages[idx] = msg_copy

        return pruned_messages

    # --- Message Normalization & Turn-Safe Sliding Window Pruner ---

    def _normalize_messages_list(self, messages: Any) -> list[dict[str, Any]]:
        """Flattens strings, JSON strings, envelope dicts, or nested lists into a clean list[dict]."""
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except Exception:
                return [{"role": "user", "content": messages}]

        if isinstance(messages, dict):
            if "messages" in messages and isinstance(messages["messages"], list):
                messages = messages["messages"]
            elif "role" in messages:
                messages = [messages]
            else:
                return [{"role": "user", "content": json.dumps(messages)}]

        flat: list[dict[str, Any]] = []
        if isinstance(messages, list):
            for item in messages:
                if isinstance(item, list):
                    for sub in item:
                        if isinstance(sub, dict) and "role" in sub:
                            flat.append(dict(sub))
                        elif isinstance(sub, str):
                            flat.append({"role": "user", "content": sub})
                elif isinstance(item, dict):
                    if "role" in item:
                        flat.append(dict(item))
                    elif "messages" in item and isinstance(item["messages"], list):
                        for sub in item["messages"]:
                            if isinstance(sub, dict) and "role" in sub:
                                flat.append(dict(sub))
                    else:
                        flat.append({"role": "user", "content": json.dumps(item)})
                elif isinstance(item, str):
                    flat.append({"role": "user", "content": item})

        return flat if flat else [{"role": "user", "content": str(messages)}]

    def prepare_budgeted_payload(
        self,
        messages: Any,
        requested_max_new_tokens: int,
        apply_vision_pruning: bool = True,
    ) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
        """
        1. Normalizes incoming message structures.
        2. Strips stale camera frames ('V' key) from past turns outside the Ephemeral Vision Buffer.
        3. Pins 'developer' / 'system' instructions + Context Bank ('M' key).
        4. Prunes oldest (user, assistant) turn pairs together so Gemma 4's strict
           alternating turn structure never breaks.
        5. Clamps `max_new_tokens` dynamically so `prompt + max_tokens` never overflows `n_ctx`.
        """
        effective_n_ctx = self.get_effective_n_ctx()
        normalized = self._normalize_messages_list(messages)

        working_msgs = (
            self.prune_ephemeral_vision_frames(normalized)
            if apply_vision_pruning
            else normalized
        )

        pinned_msgs: list[dict[str, Any]] = []
        chat_turns: list[dict[str, Any]] = []

        for m in working_msgs:
            if m.get("role") in ("developer", "system"):
                pinned_msgs.append(dict(m))
            else:
                chat_turns.append(dict(m))

        # Inject Context Bank ('M' key) into pinned developer/system instructions if active
        bank_text, bank_tokens = self._get_context_bank_block()
        if bank_text:
            if pinned_msgs and isinstance(pinned_msgs[0].get("content"), str):
                combined_sys = f"{pinned_msgs[0]['content']}\n\n{bank_text}"
                pinned_msgs[0] = {"role": pinned_msgs[0]["role"], "content": combined_sys}
            else:
                pinned_msgs.append({"role": "developer", "content": bank_text})

        pinned_tokens = sum(self.count_message_tokens(m) for m in pinned_msgs)

        desired_gen_tokens = max(32, int(requested_max_new_tokens))
        max_prompt_budget = (
            effective_n_ctx - desired_gen_tokens - self.budget.safety_margin
        )
        available_history_budget = max(512, max_prompt_budget - pinned_tokens)

        kept_turns_reversed: list[dict[str, Any]] = []
        used_history_tokens = 0

        idx = len(chat_turns) - 1
        # Always include the latest trailing turn triggering this inference
        if idx >= 0:
            latest_msg = chat_turns[idx]
            used_history_tokens += self.count_message_tokens(latest_msg)
            kept_turns_reversed.append(latest_msg)
            idx -= 1

        # Walk backward in (user, assistant/model) pairs so turn alternation is preserved
        while idx >= 0:
            curr_msg = chat_turns[idx]
            role = curr_msg.get("role")

            if (
                role in ("assistant", "model")
                and idx - 1 >= 0
                and chat_turns[idx - 1].get("role") == "user"
            ):
                user_msg = chat_turns[idx - 1]
                pair_tokens = (
                    self.count_message_tokens(curr_msg)
                    + self.count_message_tokens(user_msg)
                )
                if used_history_tokens + pair_tokens <= available_history_budget:
                    kept_turns_reversed.append(curr_msg)
                    kept_turns_reversed.append(user_msg)
                    used_history_tokens += pair_tokens
                    idx -= 2
                else:
                    break
            else:
                msg_tokens = self.count_message_tokens(curr_msg)
                if used_history_tokens + msg_tokens <= available_history_budget:
                    kept_turns_reversed.append(curr_msg)
                    used_history_tokens += msg_tokens
                    idx -= 1
                else:
                    break

        kept_turns = list(reversed(kept_turns_reversed))

        # Gemma 4 guardrail: first non-developer/non-system turn must be 'user'
        while len(kept_turns) > 1 and kept_turns[0].get("role") in ("assistant", "model"):
            dropped = kept_turns.pop(0)
            used_history_tokens -= self.count_message_tokens(dropped)

        # Strip internal caching/timestamp keys before passing to llama_cpp
        clean_messages: list[dict[str, Any]] = []
        for m in pinned_msgs + kept_turns:
            clean_messages.append({k: v for k, v in m.items() if not k.startswith("_")})

        total_prompt_tokens = pinned_tokens + used_history_tokens + 2
        safe_max_new_tokens = max(
            16,
            min(
                int(requested_max_new_tokens),
                effective_n_ctx - total_prompt_tokens - self.budget.safety_margin,
            ),
        )

        telemetry = {
            "n_ctx": effective_n_ctx,
            "pinned_tokens": pinned_tokens,
            "context_bank_tokens": bank_tokens,
            "history_tokens": used_history_tokens,
            "total_prompt_tokens": total_prompt_tokens,
            "safe_max_new_tokens": safe_max_new_tokens,
            "messages_kept": len(clean_messages),
            "messages_dropped": max(0, len(working_msgs) - len(clean_messages)),
        }
        return clean_messages, safe_max_new_tokens, telemetry

    def get_token_telemetry(
        self, messages: Any, requested_max_new_tokens: int = 512
    ) -> dict[str, int]:
        """Pyro5 endpoint so the client UI can inspect exact token counts before/after calls."""
        _, _, telemetry = self.prepare_budgeted_payload(
            messages=messages,
            requested_max_new_tokens=requested_max_new_tokens,
        )
        return telemetry

    # =========================================================================
    # CORE INFERENCE & STREAMING ENDPOINTS
    # =========================================================================

    def inference(self, messages, max_new_tokens: int, debug: bool = False) -> str:
        resp = self.inference_and_get_response_object(messages, max_new_tokens, debug=debug)
        return str(resp["choices"][0]["message"]["content"]).strip()

    def emote_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = False,
        debug: bool = args.verbose,
    ):
        try:
            structured_emotion_output_schema: dict = {
                "type": "object",
                "properties": {
                    "emotion": {
                        "type": "string",
                        "enum": ["angry", "disgust", "fear", "happy", "neutral", "sad"],
                    },
                    "statement": {"type": "string"},
                },
                "required": ["emotion", "statement"],
            }

            _i = time.time()
            with self.inference_lock:
                budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                    messages=messages,
                    requested_max_new_tokens=max_new_tokens,
                )

                payload: dict = {
                    "messages": budgeted_messages,
                    "max_tokens": int(safe_max_tokens),
                    "temperature": float(temperature),
                    "top_p": float(top_p),
                    "stop": self.TARGET_STOPS,
                    "stream": bool(stream),
                    "repeat_penalty": 1.15,  # Penalizes tokens that already appeared (1.0 = off)
                    "frequency_penalty": 0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                    "presence_penalty": 0.3,  # Flat penalty if a token appeared at least
                    "response_format": {
                        "type": "json_object",
                        "schema": structured_emotion_output_schema,
                    },
                }

                if debug:
                    _response = self.model.create_chat_completion(**payload)
                else:
                    with silence_annoying_logging():
                        _response = self.model.create_chat_completion(**payload)

            if debug:
                printTotalRuntime(_i, "emote_inference")
            return _response

        except Exception as e:
            print(f"\n[SERVER ERROR in emote_inference]: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            raise e

    def inference_and_get_response_object(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = False,
        debug: bool = args.verbose,
    ):
        try:
            _i = time.time()
            with self.inference_lock:
                budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                    messages=messages,
                    requested_max_new_tokens=max_new_tokens,
                )

                payload: dict = {
                    "messages": budgeted_messages,
                    "max_tokens": int(safe_max_tokens),
                    "temperature": float(temperature),
                    "top_p": float(top_p),
                    "stop": self.TARGET_STOPS,
                    "stream": bool(stream),
                    "repeat_penalty": 1.15,  # Penalizes tokens that already appeared (1.0 = off)
                    "frequency_penalty": 0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                    "presence_penalty": 0.3,  # Flat penalty if a token appeared at least
                }

            _i = time.time()
            with self.inference_lock:
                if debug:
                    _response = self.model.create_chat_completion(**payload)
                else:
                    with silence_annoying_logging():
                        _response = self.model.create_chat_completion(**payload)

            if debug and not stream:
                printTotalRuntime(_i, "inference_and_get_response_object")
            return _response

        except Exception as e:
            traceback.print_exc()
            raise e

    def stream_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        stream: bool = True,
        debug: bool = args.verbose,
    ) -> Generator[str, None, None]:
        """
        Thread-safe streaming generator that:
        1. Runs pre-flight token budgeting, ephemeral camera frame pruning, and
           Gemma-4 turn-safe history trimming against the n_ctx ceiling.
        2. Holds `self.inference_lock` until generation finishes.
        """
        with self.inference_lock:
            budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                messages=messages,
                requested_max_new_tokens=max_new_tokens,
            )

            if debug:
                print(
                    f"[TOKEN MANAGER] Prompt: {telemetry['total_prompt_tokens']:,} / "
                    f"{telemetry['n_ctx']:,} | Context Bank: {telemetry['context_bank_tokens']:,} | "
                    f"Max New: {safe_max_tokens:,} | Dropped Msgs: {telemetry['messages_dropped']}"
                )

            payload: dict = {
                "messages": budgeted_messages,
                "max_tokens": int(safe_max_tokens),
                "temperature": float(temperature),
                "top_p": float(top_p),
                "stop": self.TARGET_STOPS,
                "stream": True,
                "repeat_penalty": 1.15,  # Penalizes tokens that already appeared (1.0 = off)
                "frequency_penalty": 0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                "presence_penalty": 0.3,  # Flat penalty if a token appeared at least
            }

            if debug:
                stream_gen = self.model.create_chat_completion(**payload)
            else:
                with silence_annoying_logging():
                    stream_gen = self.model.create_chat_completion(**payload)

            for chunk in stream_gen:
                delta = chunk["choices"][0]["delta"]
                if "content" in delta and delta["content"] is not None:
                    yield delta["content"]

    def stream_sentence_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        min_sentence_chars: int = 18,
        debug: bool = args.verbose,
    ) -> Generator[str, None, None]:
        """
        Pyro5 streaming generator that wraps `stream_inference` in an abbreviation-aware
        sentence boundary buffer for low-latency Kokoro TTS synthesis.
        Yields complete sentences as soon as boundary punctuation is detected.
        """
        buffer = ""
        token_gen = self.stream_inference(
            messages=messages,
            max_new_tokens=max_new_tokens,
            temperature=temperature,
            top_p=top_p,
            stream=True,
            debug=debug,
        )

        for token_delta in token_gen:
            buffer += token_delta
            parts = self._SENTENCE_SPLIT_RE.split(buffer)
            if len(parts) <= 1:
                continue

            assembled = ""
            for segment in parts[:-1]:
                candidate = f"{assembled} {segment}".strip() if assembled else segment.strip()
                last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""

                if len(candidate) < min_sentence_chars or last_word in self._ABBREVIATIONS:
                    assembled = candidate
                else:
                    yield candidate
                    assembled = ""

            tail = parts[-1]
            buffer = f"{assembled} {tail}".lstrip() if assembled else tail

        final_tail = buffer.strip()
        if final_tail:
            yield final_tail

    def stream_dual_inference(
        self,
        messages,
        max_new_tokens: int,
        temperature: float = 0.085,
        top_p: float = 0.9,
        min_sentence_chars: int = 18,
        debug: bool = args.verbose,
    ) -> Generator[dict[str, str], None, None]:
        """
        Unified Pyro5 streaming generator that yields BOTH:
        - `{"type": "token", "text": delta}` immediately for the OpenGL UI console
        - `{"type": "sentence", "text": sentence}` on sentence boundaries for Kokoro TTS
        """
        buffer = ""
        token_gen = self.stream_inference(
            messages=messages,
            max_new_tokens=max_new_tokens,
            temperature=temperature,
            top_p=top_p,
            stream=True,
            debug=debug,
        )

        for token_delta in token_gen:
            yield {"type": "token", "text": token_delta}
            buffer += token_delta

            parts = self._SENTENCE_SPLIT_RE.split(buffer)
            if len(parts) <= 1:
                continue

            assembled = ""
            for segment in parts[:-1]:
                candidate = f"{assembled} {segment}".strip() if assembled else segment.strip()
                last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""

                if len(candidate) < min_sentence_chars or last_word in self._ABBREVIATIONS:
                    assembled = candidate
                else:
                    yield {"type": "sentence", "text": candidate}
                    assembled = ""

            tail = parts[-1]
            buffer = f"{assembled} {tail}".lstrip() if assembled else tail

        final_tail = buffer.strip()
        if final_tail:
            yield {"type": "sentence", "text": final_tail}

    # =========================================================================
    # MULTIMODAL ENDPOINTS (IMAGE, VIDEO MJPEG, & AUDIO)
    # =========================================================================

    def image_inference(self, prompt: str, image_bytes: bytes):
        if not self.mmproj_file:
            raise RuntimeError("Cannot call image_inference unless an mmproj_file is provided.")

        try:
            actual_bytes = unwrap_pyro_bytes(image_bytes)

            # Fast magic-byte header inspection (avoids Pillow decode overhead)
            if actual_bytes.startswith(b"\xff\xd8\xff"):
                detected_format = "jpeg"
            elif actual_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                detected_format = "png"
            elif actual_bytes.startswith(b"RIFF") and actual_bytes[8:12] == b"WEBP":
                detected_format = "webp"
            else:
                with Image.open(BytesIO(actual_bytes)) as img:
                    detected_format = img.format.lower() if img.format else "jpeg"

            base64_image = base64.b64encode(actual_bytes).decode("ascii")
            image_data_url = f"data:image/{detected_format};base64,{base64_image}"
            sync_prompt = f"<image>\nContext: The user provided this image file.\nInstruction: {prompt}"

            with self.inference_lock:
                with silence_annoying_logging():
                    return self.model.create_chat_completion(
                        messages=[
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": sync_prompt},
                                    {"type": "image_url", "image_url": {"url": image_data_url}},
                                ],
                            }
                        ],
                        max_tokens=512,
                        temperature=0.25,
                        repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                        frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                        presence_penalty=0.3,  # Flat penalty if a token appeared at least
                    )

        except Exception as e:
            print(f'PROMPT:"{prompt}" [!!! SERVER CRASH DETECTED IN IMAGE INFERENCE !!!]')
            traceback.print_exc()
            raise e

    def video_inference_payload(
        self, payload: list, motion_jpeg: bytes = None, max_frames: int = 8
    ) -> dict:
        t_start = time.time()

        # Unwrap Pyro5/Serpent base64 dict directly into raw bytes (DO NOT cast to str first)
        motion_jpeg = unwrap_pyro_bytes(motion_jpeg)

        if not self.mmproj_file or not self.model:
            raise RuntimeError("Multimodal model or mmproj_file is uninitialized.")

        if not motion_jpeg:
            raise ValueError("motion_jpeg payload is empty.")

        try:
            if isinstance(payload, str):
                payload = json.loads(payload)

            raw_splits = motion_jpeg.split(b"\xff\xd8")
            frames: list[bytes] = [
                b"\xff\xd8" + part for part in raw_splits[1:] if part
            ]

            total_frames = len(frames)
            if total_frames == 0:
                raise ValueError("No valid JPEG SOI markers (0xFFD8) found in motion_jpeg payload.")

            if total_frames > max_frames:
                step = total_frames / max_frames
                sampled_frames = [frames[int(i * step)] for i in range(max_frames)]
            else:
                sampled_frames = frames

            content_payload: list[dict] = [
                {
                    "type": "text",
                    "text": "Context: Video stream feed from within the operating framework.",
                }
            ]

            for frame_bytes in sampled_frames:
                b64_str = base64.b64encode(frame_bytes).decode("ascii")
                content_payload.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_str}"}}
                )

            max_tokens = getattr(self, "max_output_tokens", 150)

            # Append a single message dict (with timestamp for ephemeral TTL tracking)
            messages_payload = list(payload)
            messages_payload.append(
                {
                    "role": "user",
                    "content": content_payload,
                    "_timestamp": t_start,
                }
            )

            if args.verbose:
                clear_console()
                # Print payload structure without flooding stdout with 30 base64 JPEG strings
                debug_preview = list(payload) + [
                    {
                        "role": "user",
                        "content": f"[{len(sampled_frames)} MJPEG frames attached]",
                    }
                ]

            with self.inference_lock:
                # Prune stale frames in historical turns & enforce n_ctx budget
                budgeted_messages, safe_max_tokens, telemetry = self.prepare_budgeted_payload(
                    messages=messages_payload,
                    requested_max_new_tokens=max_tokens,
                    apply_vision_pruning=True,
                )

                if args.verbose:
                    response = self.model.create_chat_completion(
                        messages=budgeted_messages,
                        max_tokens=safe_max_tokens,
                        temperature=0.2,
                        repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                        frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                        presence_penalty=0.3,  # Flat penalty if a token appeared at least
                    )
                else:
                    with silence_annoying_logging():
                        response = self.model.create_chat_completion(
                            messages=budgeted_messages,
                            max_tokens=safe_max_tokens,
                            temperature=0.2,
                            repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                            frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                            presence_penalty=0.3,  # Flat penalty if a token appeared at least
                        )

            if args.verbose:
                print(
                    f">>> [VIDEO_INFERENCE] Completed ({len(sampled_frames)} frames | "
                    f"Prompt: {telemetry['total_prompt_tokens']:,} tokens) "
                    f"in {time.time() - t_start:.2f}s"
                )
            return response

        except Exception as ex:
            tb = traceback.format_exc()
            if args.verbose:
                print(f"[VIDEO_INFERENCE ERROR]: {ex}\n{tb}", file=sys.stderr, flush=True)
            raise RuntimeError(f"Pyro5 video_inference failed: {ex}") from ex





    def video_inference(
        self, prompt: str, motion_jpeg: bytes = None, max_frames: int = 8
    ) -> dict:
        t_start = time.time()

        if (
            isinstance(prompt, (bytes, bytearray, dict))
            and motion_jpeg is None
            or isinstance(prompt, (bytes, bytearray, dict))
            and isinstance(motion_jpeg, str)
        ):
            prompt, motion_jpeg = str(motion_jpeg), prompt

        motion_jpeg = unwrap_pyro_bytes(motion_jpeg)

        if not self.mmproj_file or not self.model:
            raise RuntimeError("Multimodal model or mmproj_file is uninitialized.")

        if not motion_jpeg:
            raise ValueError("motion_jpeg payload is empty.")

        try:
            raw_splits = motion_jpeg.split(b"\xff\xd8")
            frames: list[bytes] = [
                b"\xff\xd8" + part for part in raw_splits[1:] if part
            ]

            total_frames = len(frames)
            if total_frames == 0:
                raise ValueError("No valid JPEG SOI markers (0xFFD8) found in motion_jpeg payload.")

            if total_frames > max_frames:
                step = total_frames / max_frames
                sampled_frames = [frames[int(i * step)] for i in range(max_frames)]
            else:
                sampled_frames = frames

            content_payload: list[dict] = [
                {
                    "type": "text",
                    "text": f"Context: Video stream feed from within the operating framework.\nInstruction: {prompt}",
                }
            ]

            for frame_bytes in sampled_frames:
                b64_str = base64.b64encode(frame_bytes).decode("ascii")
                content_payload.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_str}"}}
                )

            max_tokens = getattr(self, "max_output_tokens", 128)

            with self.inference_lock:
                with silence_annoying_logging():
                    response = self.model.create_chat_completion(
                        messages=[{"role": "user", "content": content_payload}],
                        max_tokens=max_tokens,
                        temperature=0.2,
                        repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                        frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                        presence_penalty=0.3,  # Flat penalty if a token appeared at least
                    )

            if args.verbose:
                print(
                    f">>> [VIDEO_INFERENCE] Completed ({len(sampled_frames)} frames) "
                    f"in {time.time() - t_start:.2f}s"
                )
            return response

        except Exception as ex:
            tb = traceback.format_exc()
            if args.verbose:
                print(f"[VIDEO_INFERENCE ERROR]: {ex}\n{tb}", file=sys.stderr, flush=True)
            raise RuntimeError(f"Pyro5 video_inference failed: {ex}") from ex

    # Alias v2 to the unified fast implementation
    video_inference_v2 = video_inference

    def audio_inference(
        self,
        prompt: str,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype: str,
        source_numpy_ndarray_shape: tuple,
        temperature: float = 0.085,
        max_new_tokens: int = 512,
    ):
        if not self.mmproj_file:
            return "cannot call function: audio_inference unless an mmproj file is provided."

        try:
            raw_bytes = unwrap_pyro_bytes(source_numpy_ndarray_to_bytes)
            raw_array = numpy.frombuffer(raw_bytes, dtype=source_numpy_ndarray_dtype).reshape(
                source_numpy_ndarray_shape
            )

            # Ultra-fast in-memory struct WAV packing
            wav_bytes = pcm16_wav_bytes_in_memory(raw_array, int(sample_rate))
            base64_audio = base64.b64encode(wav_bytes).decode("ascii")
            audio_uri = f"data:audio/wav;base64,{base64_audio}"

            instruction_messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": audio_uri}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ]

            with self.inference_lock:
                with silence_annoying_logging():
                    return self.model.create_chat_completion(
                        messages=instruction_messages,
                        max_tokens=max_new_tokens,
                        temperature=temperature,
                        repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                        frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                        presence_penalty=0.3,  # Flat penalty if a token appeared at least
                    )

        except Exception as e:
            print("!!! SERVER CRASH DETECTED IN AUDIO INFERENCE !!!")
            traceback.print_exc()
            raise e

    def audio_input_inference(
        self,
        messages: list,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype: str,
        source_numpy_ndarray_shape: tuple,
        return_full_response: bool = False,
        max_new_tokens: int = 512,
    ):
        if not self.mmproj_file:
            return "cannot call function: audio_input_inference unless an mmproj file is provided."

        try:
            raw_bytes = unwrap_pyro_bytes(source_numpy_ndarray_to_bytes)
            raw_array = numpy.frombuffer(raw_bytes, dtype=source_numpy_ndarray_dtype).reshape(
                source_numpy_ndarray_shape
            )

            wav_bytes = pcm16_wav_bytes_in_memory(raw_array, int(sample_rate))
            base64_audio = base64.b64encode(wav_bytes).decode("ascii")
            audio_uri = f"data:audio/wav;base64,{base64_audio}"

            local_messages = list(messages)
            local_messages.append(
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": audio_uri}}],
                    "_timestamp": time.time(),
                }
            )

            with self.inference_lock:
                budgeted_messages, safe_max_tokens, _ = self.prepare_budgeted_payload(
                    messages=local_messages,
                    requested_max_new_tokens=max_new_tokens,
                    apply_vision_pruning=True,
                )
                with silence_annoying_logging():
                    response = self.model.create_chat_completion(
                        messages=budgeted_messages,
                        max_tokens=safe_max_tokens,
                        temperature=0.1,
                        repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                        frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                        presence_penalty=0.3,  # Flat penalty if a token appeared at least
                    )

            if return_full_response:
                return response
            if isinstance(response, dict) and "choices" in response:
                return response["choices"][0]["message"]["content"].strip()
            return str(response).strip()

        except Exception as e:
            print("!!! SERVER CRASH DETECTED IN AUDIO INPUT INFERENCE !!!")
            traceback.print_exc()
            raise e

    # =========================================================================
    # DEDICATED DYNAMIC TOOLING / FUNCTION CALLING ENGINE
    # =========================================================================
    def _load_ai_function_lib(
        self, lib_dir: str = "/python/ai_function_lib", force_reload: bool = False
    ) -> dict[str, Any]:
        """Lazily scans /python/ai_function_lib, extracts signatures & docstrings, and caches callables."""
        cache_attr = "_cached_tool_registries"
        if not hasattr(self, cache_attr) or getattr(self, cache_attr) is None:
            setattr(self, cache_attr, {})

        registries: dict[str, dict[str, Any]] = getattr(self, cache_attr)
        if not force_reload and lib_dir in registries:
            return registries[lib_dir]

        type_map: dict[str, str] = {
            "str": "string",
            "int": "integer",
            "float": "number",
            "bool": "boolean",
            "list": "array",
            "dict": "object",
        }

        callables: dict[str, Any] = {}
        manifest: list[dict[str, Any]] = []
        canonical_names: list[str] = []
        all_arg_properties: dict[str, Any] = {}

        # Internal helpers to skip even if not prefixed with '_'
        ignored_helpers = {"is_included"}

        lib_path = Path(lib_dir)
        if lib_path.is_dir():
            for py_file in sorted(lib_path.glob("*.py")):
                if py_file.name.startswith("_"):
                    continue

                module_name = py_file.stem
                try:
                    spec = importlib.util.spec_from_file_location(module_name, py_file)
                    if not spec or not spec.loader:
                        continue
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                except Exception as e:
                    print(f"[FUNCTION_INFERENCE WARNING] Failed loading {py_file}: {e}")
                    continue

                for func_name, func in inspect.getmembers(module, inspect.isfunction):
                    if (
                        func.__module__ != module_name
                        or func_name.startswith("_")
                        or func_name in ignored_helpers
                    ):
                        continue

                    dot_name = f"{module_name}.{func_name}"
                    safe_name = f"{module_name}__{func_name}"

                    callables[dot_name] = func
                    callables[safe_name] = func
                    callables[func_name] = func
                    canonical_names.append(dot_name)

                    sig = inspect.signature(func)
                    doc = inspect.getdoc(func) or f"Executes {dot_name}"

                    try:
                        hints = get_type_hints(func)
                    except Exception:
                        hints = {}

                    params_info: dict[str, Any] = {}
                    required_params: list[str] = []

                    for p_name, param in sig.parameters.items():
                        if p_name in ("self", "cls"):
                            continue
                        hint = hints.get(p_name, str)
                        origin = getattr(hint, "__origin__", hint)
                        origin_name = getattr(origin, "__name__", str(origin)).lower()
                        json_type = type_map.get(origin_name, "string")

                        p_meta: dict[str, Any] = {"type": json_type}
                        if param.default is not inspect.Parameter.empty:
                            if param.default is not None:
                                p_meta["default"] = param.default
                        else:
                            required_params.append(p_name)

                        params_info[p_name] = p_meta
                        all_arg_properties[p_name] = {"type": json_type}

                    manifest.append(
                        {
                            "function": dot_name,
                            "description": doc,
                            "parameters": params_info,
                            "required": required_params,
                        }
                    )

        registry_entry = {
            "callables": callables,
            "manifest": manifest,
            "canonical_names": canonical_names,
            "all_arg_properties": all_arg_properties,
        }
        registries[lib_dir] = registry_entry
        if self.verbose or force_reload:
            print(
                f"[FUNCTION_INFERENCE] Loaded {len(canonical_names)} tools from {lib_dir}: {canonical_names}"
            )
        return registry_entry

    def function_inference(
        self,
        messages,
        max_new_tokens: int = 512,
        temperature: float = 0.05,
        lib_dir: str = args.ai_function_lib,
        reload_tools: bool = False,
        synthesize_response: bool = True,
        debug: bool = args.verbose,
    ) -> dict[str, Any]:
        """
        Dedicated Pyro5 endpoint for Gemma-4 tool/function calling against /python/ai_function_lib.
        Leaves all existing Gemma4Server inference methods untouched.
        """
        try:
            registry = self._load_ai_function_lib(lib_dir=lib_dir, force_reload=reload_tools)
            callables = registry["callables"]
            manifest = registry["manifest"]
            canonical_names = registry["canonical_names"]
            all_arg_properties = registry["all_arg_properties"]

            normalized_messages = self._normalize_messages_list(messages)

            routing_prompt = (
                "You are a function-calling router with access to the following Python functions:\n"
                f"{json.dumps(manifest, indent=2)}\n\n"
                "Analyze the user's request:\n"
                "1. If a function in the list can fulfill the request, set 'call_function' to true, "
                "set 'function_name' to the exact 'filename.function' name, and populate 'arguments' with the required key-value pairs.\n"
                "2. If no function applies, set 'call_function' to false, set 'function_name' to 'none', "
                "and provide your response in 'direct_reply'."
            )

            router_messages = [
                {"role": "developer", "content": routing_prompt}
            ] + normalized_messages

            router_schema: dict = {
                "type": "object",
                "properties": {
                    "call_function": {"type": "boolean"},
                    "function_name": {
                        "type": "string",
                        "enum": canonical_names + ["none"],
                    },
                    "arguments": {
                        "type": "object",
                        "properties": all_arg_properties,
                    },
                    "direct_reply": {"type": "string"},
                },
                "required": ["call_function", "function_name", "arguments"],
            }

            _i = time.time()
            with self.inference_lock:
                budgeted_router_msgs, safe_router_max_tokens, _ = self.prepare_budgeted_payload(
                    messages=router_messages,
                    requested_max_new_tokens=max_new_tokens,
                )

                # Pass 1: Zero-penalty grammar-constrained routing pass
                router_payload: dict = {
                    "messages": budgeted_router_msgs,
                    "max_tokens": int(safe_router_max_tokens),
                    "temperature": float(temperature),
                    "top_p": 0.95,
                    "stop": self.TARGET_STOPS,
                    "stream": False,
                    "repeat_penalty": 1.0,
                    "frequency_penalty": 0.0,
                    "presence_penalty": 0.0,
                    "response_format": {
                        "type": "json_object",
                        "schema": router_schema,
                    },
                }

                if debug:
                    router_resp = self.model.create_chat_completion(**router_payload)
                else:
                    with silence_annoying_logging():
                        router_resp = self.model.create_chat_completion(**router_payload)

            raw_decision = self.get_text_content(router_resp)
            decision = json.loads(raw_decision)

            if debug:
                printTotalRuntime(_i, "function_inference [router pass]")
                print(f"[FUNCTION_INFERENCE DECISION]: {json.dumps(decision, indent=2)}")

            if not decision.get("call_function") or decision.get("function_name") == "none":
                return {
                    "called": False,
                    "status": "no_tool_needed",
                    "function_name": None,
                    "arguments": {},
                    "result": None,
                    "response": decision.get("direct_reply", raw_decision),
                }

            target_fn_name = decision["function_name"]
            raw_args = decision.get("arguments") or {}
            target_fn = callables.get(target_fn_name)

            if not target_fn:
                raise KeyError(f"Function '{target_fn_name}' is not registered in {lib_dir}.")

            sig = inspect.signature(target_fn)
            bound_kwargs = {k: v for k, v in raw_args.items() if k in sig.parameters}

            try:
                fn_result = target_fn(**bound_kwargs)
                exec_status = "success"
            except Exception as fn_err:
                fn_result = f"{type(fn_err).__name__}: {fn_err}"
                exec_status = "error"

            if not synthesize_response:
                return {
                    "called": True,
                    "status": exec_status,
                    "function_name": target_fn_name,
                    "arguments": bound_kwargs,
                    "result": fn_result,
                    "response": None,
                }

            # Pass 2: Natural language synthesis via existing inference method
            synthesis_messages = normalized_messages + [
                {
                    "role": "assistant",
                    "content": f"Executed `{target_fn_name}({json.dumps(bound_kwargs)})`.",
                },
                {
                    "role": "user",
                    "content": (
                        f"Execution result ({exec_status}):\n"
                        f"{json.dumps(fn_result, default=str)}\n\n"
                        "Summarize or answer the user's request based on this output."
                    ),
                },
            ]

            model_response = self.inference_and_get_response_object(
                synthesis_messages, max_new_tokens=max_new_tokens, debug=debug
            )

            clear_console()

            final_text = str(model_response["choices"][0]["message"]["content"]).strip()
            return {
                "called": True,
                "status": exec_status,
                "function_name": target_fn_name,
                "arguments": bound_kwargs,
                "result": fn_result,
                "response": final_text,
            }

        except Exception as e:
            print(f"\n[SERVER ERROR in function_inference]: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            raise e



    def multi_inference(
        self,
        messages,
        max_new_tokens: int = 512,
        temperature: float = 0.05,
        lib_dir: str = args.ai_function_lib,
        reload_tools: bool = False,
        debug: bool = args.verbose,
    ) -> dict[str, Any]:
        """
        Dedicated Pyro5 endpoint for Gemma-4 tool/function calling against /python/ai_function_lib.
        Accepts str, JSON str, single message dict, envelope dict {"messages": [...]},
        or list[dict] (including multi-developer payloads).
        """
        try:
            registry = self._load_ai_function_lib(lib_dir=lib_dir, force_reload=reload_tools)
            callables = registry["callables"]
            manifest = registry["manifest"]
            canonical_names = registry["canonical_names"]
            all_arg_properties = registry["all_arg_properties"]

            raw_messages = self._normalize_messages_list(messages)

            # 2. Sanitize content values and deduplicate identical consecutive blocks
            cleaned_messages: list[dict] = []
            for msg in raw_messages:
                role = str(msg.get("role", "user")).strip().lower()
                content = msg.get("content", "")
                if isinstance(content, dict):
                    content = json.dumps(content)
                elif isinstance(content, list):
                    # Preserve multimodal list if needed by Pass 2, or stringify if pure dicts
                    if not all(isinstance(part, dict) and "type" in part for part in content):
                        content = json.dumps(content)
                elif not isinstance(content, str):
                    content = str(content)

                normalized_item = {"role": role, "content": content}
                if cleaned_messages and cleaned_messages[-1] == normalized_item:
                    continue
                cleaned_messages.append(normalized_item)

            # 3. Separate system/developer context from conversation turns
            dev_blocks: list[str] = []
            conv_turns: list[dict] = []

            for msg in cleaned_messages:
                if msg["role"] in ("developer", "system"):
                    text_val = (
                        msg["content"]
                        if isinstance(msg["content"], str)
                        else json.dumps(msg["content"])
                    )
                    dev_blocks.append(text_val)
                else:
                    conv_turns.append(msg)

            # If all messages were "developer"/"system" (like payload.json), promote the last
            # block to the active "user" turn so create_chat_completion has a valid prompt target.
            if not conv_turns and dev_blocks:
                active_user_prompt = dev_blocks.pop()
                conv_turns.append({"role": "user", "content": active_user_prompt})
            elif conv_turns and conv_turns[-1]["role"] != "user":
                conv_turns.append({"role": "user", "content": "Please proceed with the above context."})

            # Rebuild normalized_messages with a single consolidated developer block + valid turns
            normalized_messages: list[dict] = []
            if dev_blocks:
                normalized_messages.append(
                    {"role": "developer", "content": "\n\n".join(dev_blocks)}
                )
            normalized_messages.extend(conv_turns)

            # 4. Build router_messages with a single combined developer prompt
            routing_prompt = (
                "You are a function-calling router with access to the following Python functions:\n"
                f"{json.dumps(manifest, indent=2)}\n\n"
                "Analyze the user's request:\n"
                "1. If a function in the list can fulfill the request, set 'call_function' to true, "
                "set 'function_name' to the exact 'filename.function' name, and populate 'arguments' with the required key-value pairs.\n"
                "2. If no function applies, set 'call_function' to false, set 'function_name' to 'none', "
                "and provide your response in 'direct_reply'."
            )

            combined_dev_prompt = (
                routing_prompt
                + ("\n\n--- SESSION CONTEXT ---\n" + "\n\n".join(dev_blocks) if dev_blocks else "")
            )

            # For the text-only router pass, ensure conv_turns have string content
            router_conv_turns: list[dict] = []
            for turn in conv_turns:
                c = turn["content"]
                if isinstance(c, list):
                    text_parts = [
                        p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text"
                    ]
                    c = "\n".join(text_parts) if text_parts else json.dumps(c)
                router_conv_turns.append({"role": turn["role"], "content": str(c)})

            router_messages = [
                {"role": "developer", "content": combined_dev_prompt}
            ] + router_conv_turns

            router_schema: dict = {
                "type": "object",
                "properties": {
                    "call_function": {"type": "boolean"},
                    "function_name": {
                        "type": "string",
                        "enum": canonical_names + ["none"],
                    },
                    "arguments": {
                        "type": "object",
                        "properties": all_arg_properties,
                    },
                    "direct_reply": {"type": "string"},
                },
                "required": ["call_function", "function_name", "arguments"],
            }

            _i = time.time()
            with self.inference_lock:
                budgeted_router_msgs, safe_router_max_tokens, _ = self.prepare_budgeted_payload(
                    messages=router_messages,
                    requested_max_new_tokens=max_new_tokens,
                    apply_vision_pruning=False,
                )

                # Pass 1: Zero-penalty grammar-constrained routing pass
                router_payload: dict = {
                    "messages": budgeted_router_msgs,
                    "max_tokens": int(safe_router_max_tokens),
                    "temperature": float(temperature),
                    "top_p": 0.95,
                    "stop": self.TARGET_STOPS,
                    "stream": False,
                    "repeat_penalty": 1.0,
                    "frequency_penalty": 0.0,
                    "presence_penalty": 0.0,
                    "response_format": {
                        "type": "json_object",
                        "schema": router_schema,
                    },
                }

                if debug:
                    router_resp = self.model.create_chat_completion(**router_payload)
                else:
                    with silence_annoying_logging():
                        router_resp = self.model.create_chat_completion(**router_payload)

            raw_decision = self.get_text_content(router_resp)
            decision = json.loads(raw_decision)

            printTotalRuntime(_i, "function_inference [router pass]")
            #print(f"[FUNCTION_INFERENCE DECISION]: {json.dumps(decision, indent=2)}")

            if not decision.get("call_function") or decision.get("function_name") == "none":
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": decision.get("direct_reply", raw_decision),
                            }
                        }
                    ]
                }

            target_fn_name = decision["function_name"]
            raw_args = decision.get("arguments") or {}
            target_fn = callables.get(target_fn_name)

            if not target_fn:
                raise KeyError(f"Function '{target_fn_name}' is not registered in {lib_dir}.")

            sig = inspect.signature(target_fn)
            bound_kwargs = {k: v for k, v in raw_args.items() if k in sig.parameters}

            try:
                fn_result = target_fn(**bound_kwargs)
                exec_status = "success"
            except Exception as fn_err:
                fn_result = f"{type(fn_err).__name__}: {fn_err}"
                exec_status = "error"

            #if not synthesize_response: return {"called": True, "status": exec_status,  "function_name": target_fn_name, "arguments": bound_kwargs, "result": fn_result, "response": None }

            # Pass 2: Natural language synthesis via existing inference method
            synthesis_messages = normalized_messages + [
                {
                    "role": "assistant",
                    "content": f"Executed `{target_fn_name}({json.dumps(bound_kwargs)})`.",
                },
                {
                    "role": "user",
                    "content": (
                        f"Execution result ({exec_status}):\n"
                        f"{json.dumps(fn_result, default=str)}\n\n"
                        "Summarize or answer the user's request based on this output."
                    ),
                },
            ]
            response = self.inference_and_get_response_object(
                synthesis_messages, max_new_tokens=max_new_tokens, debug=debug
            )
            return response["choices"][0]["message"]
            #final_text = str(model_response["choices"][0]["message"]["content"]).strip()
            #return { "called": True,"status": exec_status, "function_name": target_fn_name,"arguments": bound_kwargs,"response": final_text,}

        except Exception as e:
            print(f"\n[SERVER ERROR in function_inference]: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            raise e

    def close(self):
        if hasattr(self, "model") and self.model is not None:
            self.model.close()


class InitConfig:
    @staticmethod
    def build(json_config_path: str) -> "InitConfig":
        with open(json_config_path, "r") as conf:
            return InitConfig(**json.loads(conf.read().strip()))

    def __init__(self, gguf_file, mmproj_file, instruction_path, threads, port, server_name):
        self.gguf_file = gguf_file
        self.mmproj_file = mmproj_file
        self.instruction_path = instruction_path
        self.threads = threads
        self.port = port
        self.server_name = server_name


if __name__ == "__main__":
    clear_console()
    if args.override_ctx > 0:
        print(f"context_window_size = {args.override_ctx}")

    _config: InitConfig = InitConfig.build(args.config_json_filepath)

    model = Gemma4Server(
        _config.gguf_file,
        _config.mmproj_file,
        verbose=args.verbose,
        threads=_config.threads,
    )
    print("[SUCCESS] Core LLM Engine Context loaded and stabilized.")

    with open(_config.instruction_path, "r") as f:
        system_instructions: str = (
            f.read().strip().replace("@_max_new_tokens", str(args.max_new_tokens))
        )

    init_prompts: list[str] = ["State Your full designation, the time and date please."]
    for init_prompt in init_prompts:
        payload = Gemma4Server.basic_message(system_instructions, init_prompt)
        print("user:", f'"{init_prompt.strip()}"')

        _inference_time = time.time()
        for sentence in model.stream_sentence_inference(payload, args.max_new_tokens):
            print(sentence, end="", flush=True)
        print()
        print("inference completed in", getTotalRuntime(_inference_time))

    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=_config.port)
    registered_uri = str(
        daemon.register(obj_or_class=model, objectId=_config.server_name)
    )
    daemon_uri = registered_uri.replace("0.0.0.0", socket.gethostname().lower())

    print(f"startup complete [{getTotalRuntime(_init_time)}]: {daemon_uri}")
    print(f"kill -9 {os.getpid()}")

    try:
        daemon.requestLoop()
    finally:
        model.close()
        os._exit(0)
