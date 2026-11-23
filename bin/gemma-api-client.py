#!/usr/bin/env python3
"""Gemma4Server - Streamlined Cloud Gateway

Hardware-independent Pyro5 service routing LLM, streaming, audio,
and multimodal video requests directly to Google Gemini Pro.
"""

import argparse
import base64
import json
import os
import random
import signal
import socket
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Generator

import colorama

from google import genai
import numpy
from PIL import Image
import Pyro5.api
import soundfile

# ---------------------------------------------------------------------------
# CLI Argument Parsing
# ---------------------------------------------------------------------------
try:
    parser = argparse.ArgumentParser(description="Gemini Cloud Gateway Server")
    parser.add_argument("-c", "--config_json_filepath", type=str, required=True, help="/path/to/config.json")
    parser.add_argument("-d", "--verbose", action="store_true", help="Enable verbose diagnostics")
    parser.add_argument("-mxt", "--max_new_tokens", type=int, default=1000, help="Max new tokens to generate (default 1000)")
    args = parser.parse_args()
except Exception as e:
    print(f"error parsing arguments: {e}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------------------
# Process & Signal Lifecycle Guards
# ---------------------------------------------------------------------------
def force_terminate_hook(exctype, value, tb):
    print("--- CRITICAL EXCEPTION: FORCING TERMINATION ---", file=sys.stderr)
    traceback.print_exception(exctype, value, tb)
    os._exit(1)


sys.excepthook = force_terminate_hook
_init_time = time.time()


def handle_exit(sig, frame):
    print(f"\nSignal {sig} received. Terminating gracefully.")
    os._exit(0)


signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
signal.signal(signal.SIGQUIT, handle_exit)


# ---------------------------------------------------------------------------
# Telemetry Helpers
# ---------------------------------------------------------------------------
def getTotalRuntime(start, _message=None):
    minutes, seconds = divmod(time.time() - start, 60)
    if _message:
        return f"{_message} completed in {int(minutes)} minutes, {int(seconds):02d} seconds"
    return f"{int(minutes)} minutes and {int(seconds):02d} seconds"


def printTotalRuntime(start, _message=None):
    print(getTotalRuntime(start, _message))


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
    os.system("cls" if os.name == "nt" else "clear")


# ---------------------------------------------------------------------------
# Media Processing Utility
# ---------------------------------------------------------------------------
class MediaServer:
    _tmp_media_dir = "/python/_tmp_media_dir"

    @staticmethod
    def process_incomming_wav(audio_payload, sample_rate) -> str:
        raw_bytes = audio_payload["bytes"]
        dtype = audio_payload["dtype"]
        shape = audio_payload["shape"]
        if isinstance(raw_bytes, dict) or not isinstance(raw_bytes, (bytes, bytearray)):
            import serpent
            raw_bytes = serpent.tobytes(raw_bytes)

        audio_array = numpy.frombuffer(raw_bytes, dtype=dtype).reshape(shape)
        return MediaServer.save_wav(audio_array, sample_rate)

    @staticmethod
    def save_wav(audio_array: numpy.ndarray, sample_rate: int) -> str:
        if audio_array.ndim > 1:
            audio_array = audio_array.T
        Path(MediaServer._tmp_media_dir).mkdir(parents=True, exist_ok=True)
        seed_string = str((time.time() * random.randint(1, 10))).replace(".", "-")
        output_filename = f"{MediaServer._tmp_media_dir}/user_input-{seed_string}.wav"
        soundfile.write(output_filename, audio_array, sample_rate)
        return output_filename


# ---------------------------------------------------------------------------
# Core RPC Service (Gemini Cloud Gateway)
# ---------------------------------------------------------------------------
@Pyro5.api.expose
class Gemma4Server:
    @staticmethod
    def system_instruction(instructions) -> list[dict]:
        instructions = json.dumps(instructions, indent=2) if isinstance(instructions, dict) else instructions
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

    def __init__(self, model_name: str = "gemini-1.5-pro", verbose: bool = False):
        self.model_name = model_name
        self.verbose = verbose
        self.media = MediaServer()
        self.inference_lock = threading.Lock()

        # Auth from environment
        self.api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not self.api_key:
            print("[WARN] GEMINI_API_KEY not found in environment!", file=sys.stderr)
        genai.configure(api_key=self.api_key)

        print(f"[SET-UP] Gemma4Server ready. Model: '{self.model_name}' | RPC: Pyro5")

    def _format_messages_for_gemini(self, messages):
        """Converts OpenAI-formatted message list into Gemini system_instruction + contents."""
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except Exception:
                messages = [{"role": "user", "content": messages}]

        system_instruction = None
        contents = []

        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")

            if isinstance(content, list):
                text_parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
                content_str = " ".join(text_parts)
            else:
                content_str = str(content)

            if role in ("system", "developer"):
                system_instruction = content_str
            elif role == "assistant":
                contents.append({"role": "model", "parts": [content_str]})
            else:
                contents.append({"role": "user", "parts": [content_str]})

        if not contents and system_instruction:
            contents.append({"role": "user", "parts": ["Hello"]})

        return system_instruction, contents

    def inference(self, messages, max_new_tokens: int = args.max_new_tokens, debug: bool = False):
        res = self.inference_and_get_response_object(messages, max_new_tokens, debug=debug)
        return str(res["choices"][0]["message"]["content"]).strip()

    def inference_and_get_response_object(
        self,
        messages,
        max_new_tokens: int = args.max_new_tokens,
        temperature: float = 0.2,
        top_p: float = 0.9,
        debug: bool = args.verbose,
    ):
        try:
            sys_inst, contents = self._format_messages_for_gemini(messages)
            model = genai.GenerativeModel(model_name=self.model_name, system_instruction=sys_inst)
            gen_config = genai.types.GenerationConfig(
                max_output_tokens=int(max_new_tokens),
                temperature=float(temperature),
                top_p=float(top_p),
            )

            t_start = time.time()
            with self.inference_lock:
                response = model.generate_content(contents, generation_config=gen_config)

            text_output = response.text if hasattr(response, "text") else ""

            if debug or self.verbose:
                printTotalRuntime(t_start, "Gemini API inference")

            # Preserves OpenAI/llama_cpp dictionary structure for backward compatibility
            return {
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": text_output,
                        },
                        "finish_reason": "stop",
                    }
                ]
            }
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Gemini API inference failed: {e}") from e

    def stream_inference(
        self,
        messages,
        max_new_tokens: int = args.max_new_tokens,
        temperature: float = 0.2,
        top_p: float = 0.9,
        debug: bool = args.verbose,
    ) -> Generator[str, None, None]:
        try:
            sys_inst, contents = self._format_messages_for_gemini(messages)
            model = genai.GenerativeModel(model_name=self.model_name, system_instruction=sys_inst)
            gen_config = genai.types.GenerationConfig(
                max_output_tokens=int(max_new_tokens),
                temperature=float(temperature),
                top_p=float(top_p),
            )

            with self.inference_lock:
                response_stream = model.generate_content(contents, generation_config=gen_config, stream=True)
                for chunk in response_stream:
                    if chunk.text:
                        yield chunk.text
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Gemini API stream_inference failed: {e}") from e

    def image_inference(self, prompt: str, image_bytes: bytes):
        try:
            if isinstance(image_bytes, dict):
                if "data" in image_bytes:
                    actual_bytes = base64.b64decode(image_bytes["data"]) if isinstance(image_bytes["data"], str) else bytes(image_bytes["data"])
                else:
                    import serpent
                    actual_bytes = serpent.tobytes(image_bytes)
            else:
                actual_bytes = image_bytes

            img = Image.open(BytesIO(actual_bytes))
            model = genai.GenerativeModel(model_name=self.model_name)

            with self.inference_lock:
                response = model.generate_content([prompt, img])

            return {
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": response.text if hasattr(response, "text") else "",
                        },
                    }
                ]
            }
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Gemini API image_inference failed: {e}") from e

    def video_inference(self, prompt: str, motion_jpeg: bytes = None, max_frames: int = 15) -> dict:
        t_start = time.time()
        if isinstance(prompt, (bytes, bytearray, dict)) and (motion_jpeg is None or isinstance(motion_jpeg, str)):
            prompt, motion_jpeg = str(motion_jpeg), prompt

        if isinstance(motion_jpeg, dict):
            if "data" in motion_jpeg:
                motion_jpeg = base64.b64decode(motion_jpeg["data"]) if isinstance(motion_jpeg["data"], str) else bytes(motion_jpeg["data"])
            else:
                import serpent
                motion_jpeg = serpent.tobytes(motion_jpeg)

        raw_splits = motion_jpeg.split(b"\xff\xd8")
        frames = [b"\xff\xd8" + part for idx, part in enumerate(raw_splits) if idx > 0 and len(part) > 0]
        if not frames:
            raise ValueError("No valid JPEG frames found in motion_jpeg buffer.")

        total_frames = len(frames)
        if total_frames > max_frames:
            step = total_frames / max_frames
            sampled_frames = [frames[int(i * step)] for i in range(max_frames)]
        else:
            sampled_frames = frames

        pil_images = [Image.open(BytesIO(f)) for f in sampled_frames]
        model = genai.GenerativeModel(model_name=self.model_name)

        with self.inference_lock:
            response = model.generate_content([prompt] + pil_images)

        if self.verbose:
            printTotalRuntime(t_start, f"Gemini video_inference ({len(sampled_frames)} frames)")

        return {
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": response.text if hasattr(response, "text") else "",
                    },
                }
            ]
        }

    def audio_inference(
        self,
        prompt: str,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype,
        source_numpy_ndarray_shape,
        temperature: float = 0.2,
    ):
        try:
            if isinstance(source_numpy_ndarray_to_bytes, dict) or not isinstance(source_numpy_ndarray_to_bytes, (bytes, bytearray)):
                import serpent
                source_numpy_ndarray_to_bytes = serpent.tobytes(source_numpy_ndarray_to_bytes)

            raw_array = numpy.frombuffer(source_numpy_ndarray_to_bytes, dtype=source_numpy_ndarray_dtype).reshape(source_numpy_ndarray_shape)
            virtual_wav = BytesIO()
            soundfile.write(virtual_wav, raw_array, sample_rate, format="WAV", subtype="PCM_16")
            virtual_wav.seek(0)

            audio_blob = {
                "mime_type": "audio/wav",
                "data": virtual_wav.read(),
            }

            model = genai.GenerativeModel(model_name=self.model_name)
            with self.inference_lock:
                response = model.generate_content([prompt, audio_blob])

            return {
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": response.text if hasattr(response, "text") else "",
                        },
                    }
                ]
            }
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Gemini API audio_inference failed: {e}") from e

    def audio_input_inference(
        self,
        messages,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype,
        source_numpy_ndarray_shape,
        return_full_response: bool = False,
    ):
        try:
            sys_inst, contents = self._format_messages_for_gemini(messages)
            if isinstance(source_numpy_ndarray_to_bytes, dict) or not isinstance(source_numpy_ndarray_to_bytes, (bytes, bytearray)):
                import serpent
                source_numpy_ndarray_to_bytes = serpent.tobytes(source_numpy_ndarray_to_bytes)

            raw_array = numpy.frombuffer(source_numpy_ndarray_to_bytes, dtype=source_numpy_ndarray_dtype).reshape(source_numpy_ndarray_shape)
            virtual_wav = BytesIO()
            soundfile.write(virtual_wav, raw_array, sample_rate, format="WAV", subtype="PCM_16")
            virtual_wav.seek(0)

            audio_blob = {
                "mime_type": "audio/wav",
                "data": virtual_wav.read(),
            }

            model = genai.GenerativeModel(model_name=self.model_name, system_instruction=sys_inst)
            with self.inference_lock:
                response = model.generate_content(contents + [audio_blob])

            if return_full_response:
                return {
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": response.text if hasattr(response, "text") else "",
                            },
                        }
                    ]
                }
            return response.text.strip() if hasattr(response, "text") else ""
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Gemini API audio_input_inference failed: {e}") from e

    def close(self):
        pass


# ---------------------------------------------------------------------------
# Resilient Configuration Factory
# ---------------------------------------------------------------------------
class InitConfig:
    @staticmethod
    def build(json_config_path: str):
        with open(json_config_path, "r") as conf:
            return InitConfig(**json.loads(conf.read().strip()))

    def __init__(self, port: int, server_name: str, instruction_path: str = None, model_name: str = "gemini-1.5-pro", **kwargs):
        self.port = port
        self.server_name = server_name
        self.instruction_path = instruction_path
        # Auto-maps if legacy "gguf_file" or "model_name" is in config JSON
        raw_target = kwargs.get("gguf_file") or model_name
        self.model_name = raw_target if "gemini" in str(raw_target).lower() else "gemini-1.5-pro"


# ---------------------------------------------------------------------------
# Daemon Entry Point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    clear_console()
    _config: InitConfig = InitConfig.build(args.config_json_filepath)

    model = Gemma4Server(model_name=_config.model_name, verbose=args.verbose)

    # Initial gateway handshake verification
    if _config.instruction_path and Path(_config.instruction_path).exists():
        system_instructions = open(_config.instruction_path, "r").read().strip()
        system_instructions = system_instructions.replace("@_max_new_tokens", str(args.max_new_tokens))
        init_prompts = ["State your designation, the current time and date please."]

        for init_prompt in init_prompts:
            payload = Gemma4Server.basic_message(system_instructions, init_prompt)
            print(f'user: "{init_prompt}"')

            _inference_time = time.time()
            for word in model.stream_inference(payload, args.max_new_tokens):
                print(word, end="", flush=True)
            print()
            printTotalRuntime(_inference_time, "[INIT HANDSHAKE]")

    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=_config.port)
    daemon_uri = (
        str(daemon.register(obj_or_class=model, objectId=_config.server_name))
        .lower()
        .replace("0.0.0.0", socket.gethostname())
    )

    print(f"\n[DAEMON READY] Startup complete [{getTotalRuntime(_init_time)}]: {daemon_uri}")
    print(f"[DAEMON READY] Kill command: kill -9 {os.getpid()}\n")

    try:
        daemon.requestLoop()
    finally:
        model.close()

    os._exit(0)
