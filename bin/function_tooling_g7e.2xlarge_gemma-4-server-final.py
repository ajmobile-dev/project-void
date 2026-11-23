#!/usr/bin/env python3
"""
Gemma-4 Multimodal Pyro5 Inference Server
Exclusively tuned for AWS EC2 g7e.2xlarge:
- GPU: NVIDIA RTX PRO 6000 Blackwell (97,887 MiB VRAM, CUDA 13.4)
- CPU: Intel(R) Xeon(R) Platinum 8559C (4 Physical Cores / 8 vCPUs, NUMA node0)
- RAM: 64 GB DDR5-5600
Supports Gemma-4 models (E2B through 31B) + Dynamic /python/ai_function_lib Tooling.
"""

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import faulthandler
import importlib.util
import inspect
from io import BytesIO
import json
import os
from pathlib import Path
import random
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

# --- AWS g7e.2xlarge (Intel Xeon Platinum 8559C + NVIDIA Blackwell) ENV TUNING ---
def detect_xeon_physical_cores() -> int:
    """Detect physical cores on Linux x86_64 (4 physical cores / 8 threads on g7e.2xlarge)."""
    try:
        out = subprocess.check_output(
            ["lscpu", "-p=CORE"], text=True
        ).splitlines()
        cores = {line.strip() for line in out if not line.startswith("#") and line.strip()}
        if cores:
            return len(cores)
    except Exception:
        pass
    logical = os.cpu_count() or 8
    return max(1, logical // 2)


PHYSICAL_CORES_INT: int = detect_xeon_physical_cores()
LOGICAL_CORES_INT: int = os.cpu_count() or 8
PHYSICAL_CORES_STR: str = str(PHYSICAL_CORES_INT)

# Pin OpenMP / MKL to physical Xeon cores and lock CUDA to PCI bus order before loading C/C++ libs
os.environ["OMP_NUM_THREADS"] = PHYSICAL_CORES_STR
os.environ["MKL_NUM_THREADS"] = PHYSICAL_CORES_STR
os.environ["OMP_PROC_BIND"] = "close"
os.environ["OMP_PLACES"] = "cores"
os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "0")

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
        description="Gemma-4 CUDA Inference Server for AWS g7e.2xlarge (RTX PRO 6000 Blackwell)"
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


def force_terminate_hook(exctype, value, tb):
    print("--- CRITICAL EXCEPTION: FORCING TERMINATION ---", file=sys.stderr)
    traceback.print_exception(exctype, value, tb)
    os._exit(1)


sys.excepthook = force_terminate_hook


def handle_exit(sig, frame):
    print(f"signal {sig} received. Terminating.")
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
        self.gguf_file = gguf_file
        self.mmproj_file = mmproj_file
        self.media = MediaServer()
        self.verbose = verbose
        self.inference_lock = threading.Lock()

        # Exclusively tuned for AWS g7e.2xlarge (NVIDIA RTX PRO 6000 Blackwell 96GB / Xeon 8559C)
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

        # --- NVIDIA RTX PRO 6000 BLACKWELL (97,887 MiB VRAM) PARAMETER PROFILE ---
        target_gpu_layers = -1  # Offload 100% of transformer & projector layers to Blackwell VRAM
        use_mmap_flag = True    # Fast page-cache backed loading from 64 GB DDR5 host RAM into VRAM
        target_n_batch = 4096   # High-throughput prompt & multimodal evaluation on Blackwell Tensor Cores
        target_n_ubatch = 2048  # Large physical microbatch for dense CUDA prefill
        kv_cache_type = GGML_TYPE_F16  # Uncompressed FP16 KV Cache (96 GB VRAM provides massive headroom)

        model_lower = Path(self.gguf_file).name.lower()
        if any(tag in model_lower for tag in ("31b", "27b", "26b")):
            target_n_ctx = 65536
            profile_tier = "Gemma-4-27B/31B"
        elif any(tag in model_lower for tag in ("12b", "9b")):
            target_n_ctx = 65536
            profile_tier = "Gemma-4-9B/12B"
        else:
            # E2B / E4B models easily fit the full 128k context window in 96 GB VRAM
            target_n_ctx = MAX_N_CTX_SIZE
            profile_tier = "Gemma-4-E2B/E4B"

        if override_ctx > 0:
            target_n_ctx = min(override_ctx, MAX_N_CTX_SIZE)

        # If a 27B/31B model is pushed above 64k context via override_ctx, use Q8_0 KV cache for safety
        if any(tag in model_lower for tag in ("31b", "27b", "26b")) and target_n_ctx > 65536:
            kv_cache_type = GGML_TYPE_Q8_0
            kv_label = "Q8_0"
        else:
            kv_label = "F16"

        print(
            f"[CUDA BLACKWELL PROFILE] g7e.2xlarge (RTX PRO 6000 96GB) -> {profile_tier} selected "
            f"(ctx={target_n_ctx}, Xeon Threads={self.threads}/{self.batch_threads}, {kv_label} KV Cache)."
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

        print(f"Initializing Llama(**params) on NVIDIA {self.device.upper()} (RTX PRO 6000 Blackwell)...")
        self.model = Llama(**params)
        print("Model initialization complete.")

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
            if isinstance(messages, str):
                try:
                    messages = json.loads(messages)
                except Exception:
                    pass

            normalized_messages: list[dict] = []
            if isinstance(messages, dict):
                messages = [messages]

            for item in messages:
                if isinstance(item, list):
                    for sub_item in item:
                        if isinstance(sub_item, dict) and "role" in sub_item:
                            normalized_messages.append(sub_item)
                elif isinstance(item, dict) and "role" in item:
                    normalized_messages.append(item)
                elif isinstance(item, str):
                    normalized_messages.append({"role": "user", "content": item})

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
            payload: dict = {
                "messages": normalized_messages,
                "max_tokens": int(max_new_tokens),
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

            _i = time.time()
            with self.inference_lock:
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
            if isinstance(messages, str):
                try:
                    messages = json.loads(messages)
                except Exception:
                    pass

            payload: dict = {
                "messages": messages,
                "max_tokens": int(max_new_tokens),
                "temperature": float(temperature),
                "top_p": float(top_p),
                "stop": self.TARGET_STOPS,
                "stream": bool(stream),
                "repeat_penalty": 1.15,  # Penalizes tokens that already appeared (1.0 = off)
                "frequency_penalty": 0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                "presence_penalty": 0.3  # Flat penalty if a token appeared at least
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
        """Thread-safe streaming generator that holds inference_lock until generation finishes."""
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except Exception:
                pass

        payload: dict = {
            "messages": messages,
            "max_tokens": int(max_new_tokens),
            "temperature": float(temperature),
            "top_p": float(top_p),
            "stop": self.TARGET_STOPS,
            "stream": True,
            "repeat_penalty": 1.15,  # Penalizes tokens that already appeared (1.0 = off)
            "frequency_penalty": 0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
            "presence_penalty": 0.3  # Flat penalty if a token appeared at least
        }

        with self.inference_lock:
            if debug:
                stream_gen = self.model.create_chat_completion(**payload)
            else:
                with silence_annoying_logging():
                    stream_gen = self.model.create_chat_completion(**payload)

            for chunk in stream_gen:
                content = chunk["choices"][0]["delta"].get("content", "")
                if content:
                    yield content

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
                        presence_penalty=0.3  # Flat penalty if a token appeared at least
                    )

        except Exception as e:
            print(f'PROMPT:"{prompt}" [!!! SERVER CRASH DETECTED IN IMAGE INFERENCE !!!]')
            traceback.print_exc()
            raise e

    def video_inference_payload(
        self, payload: list, motion_jpeg: bytes = None, max_frames: int = 8
    ) -> dict:
        """Project an MJPEG stream into Gemma-4 via llama_cpp multimodal projector.
        Accelerated on NVIDIA RTX PRO 6000 Blackwell CUDA Tensor Cores.
        """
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

            # Append a single message dict (not a nested list) to a copy of payload
            messages_payload = list(payload)
            messages_payload.append({"role": "user", "content": content_payload})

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
                if args.verbose:
                    response = self.model.create_chat_completion(
                        messages=messages_payload,
                        max_tokens=max_tokens,
                        temperature=0.2,
                        repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                        frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                        presence_penalty=0.3  # Flat penalty if a token appeared at least
                    )
                else:
                    with silence_annoying_logging():
                        response = self.model.create_chat_completion(
                            messages=messages_payload,
                            max_tokens=max_tokens,
                            temperature=0.2,
                            repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                            frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                            presence_penalty=0.3  # Flat penalty if a token appeared at least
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





    def video_inference(
        self, prompt: str, motion_jpeg: bytes = None, max_frames: int = 8
    ) -> dict:
        """Project an MJPEG stream into Gemma-4 via llama_cpp multimodal projector.
        Accelerated on NVIDIA RTX PRO 6000 Blackwell CUDA Tensor Cores.
        """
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
                        presence_penalty=0.3  # Flat penalty if a token appeared at least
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
                        presence_penalty=0.3  # Flat penalty if a token appeared at least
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
                }
            )

            with self.inference_lock:
                with silence_annoying_logging():
                    response = self.model.create_chat_completion(
                        messages=local_messages,
                        max_tokens=max_new_tokens,
                        temperature=0.1,
                        repeat_penalty=1.15,  # Penalizes tokens that already appeared (1.0 = off)
                        frequency_penalty=0.3,  # Penalizes tokens proportional to how often they appear (0.0 = off)
                        presence_penalty=0.3  # Flat penalty if a token appeared at least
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

            if isinstance(messages, str):
                try:
                    parsed = json.loads(messages)
                    messages = parsed
                except Exception:
                    messages = [{"role": "user", "content": messages}]

            normalized_messages: list[dict] = []
            if isinstance(messages, dict):
                messages = [messages]

            for item in messages:
                if isinstance(item, list):
                    for sub_item in item:
                        if isinstance(sub_item, dict) and "role" in sub_item:
                            normalized_messages.append(sub_item)
                elif isinstance(item, dict) and "role" in item:
                    normalized_messages.append(item)
                elif isinstance(item, str):
                    normalized_messages.append({"role": "user", "content": item})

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

            # Pass 1: Zero-penalty grammar-constrained routing pass
            router_payload: dict = {
                "messages": router_messages,
                "max_tokens": int(max_new_tokens),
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

            _i = time.time()
            with self.inference_lock:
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

            # 1. Unpack string / JSON string / envelope dicts into a flat list of message dicts
            if isinstance(messages, str):
                try:
                    parsed = json.loads(messages)
                    messages = parsed
                except Exception:
                    messages = [{"role": "user", "content": messages}]

            if isinstance(messages, dict):
                if "messages" in messages and isinstance(messages["messages"], list):
                    messages = messages["messages"]
                elif "role" in messages:
                    messages = [messages]
                else:
                    messages = [{"role": "user", "content": json.dumps(messages)}]

            raw_messages: list[dict] = []
            if isinstance(messages, list):
                for item in messages:
                    if isinstance(item, list):
                        for sub_item in item:
                            if isinstance(sub_item, dict) and "role" in sub_item:
                                raw_messages.append(dict(sub_item))
                            elif isinstance(sub_item, str):
                                raw_messages.append({"role": "user", "content": sub_item})
                    elif isinstance(item, dict):
                        if "role" in item:
                            raw_messages.append(dict(item))
                        elif "messages" in item and isinstance(item["messages"], list):
                            for sub_item in item["messages"]:
                                if isinstance(sub_item, dict) and "role" in sub_item:
                                    raw_messages.append(dict(sub_item))
                        else:
                            raw_messages.append({"role": "user", "content": json.dumps(item)})
                    elif isinstance(item, str):
                        raw_messages.append({"role": "user", "content": item})

            if not raw_messages:
                raw_messages = [{"role": "user", "content": str(messages)}]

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
                    continue  # Skip exact duplicate blocks (e.g. duplicate system_memory)
                cleaned_messages.append(normalized_item)

            # 3. Separate system/developer context from conversation turns so Jinja chat templates
            #    never fail on multiple 'developer' messages or missing 'user' turns.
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
                    routing_prompt + ("\n\n--- SESSION CONTEXT ---\n" + "\n\n".join(dev_blocks) if dev_blocks else "")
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

            # Pass 1: Zero-penalty grammar-constrained routing pass
            router_payload: dict = {
                "messages": router_messages,
                "max_tokens": int(max_new_tokens),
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

            _i = time.time()
            with self.inference_lock:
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
                return  { "choices":[ {"message":{ "role":"assistant", "content":decision.get("direct_reply", raw_decision)} }] }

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
            response = self.inference_and_get_response_object(synthesis_messages, max_new_tokens=max_new_tokens, debug=debug)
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
        print("user:", f'"{init_prompt}"')


        _inference_time = time.time()
        #for word in model.stream_inference(payload, args.max_new_tokens):
        #    print(word, end="", flush=True)

        response = model.multi_inference(messages=payload)
        print(response)
        print("inference completed in", getTotalRuntime(_inference_time))

    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=_config.port)
    daemon_uri = (
        str(daemon.register(obj_or_class=model, objectId=_config.server_name))
        .lower()
        .replace("0.0.0.0", socket.gethostname())
    )

    print(f"startup complete [{getTotalRuntime(_init_time)}]: {daemon_uri}")
    print(f"kill -9 {os.getpid()}")

    try:
        daemon.requestLoop()
    finally:
        model.close()
        os._exit(0)
