'''

pip install anthropic Pyro5 Pillow numpy soundfile serpent

# Using ANTHROPIC_API_KEY from environment
export ANTHROPIC_API_KEY="sk-ant-..."
python3 claude-api-client.py --model claude-sonnet-5-5 --port 9090 --server-name claude.server

# Or pointing the same Anthropic SDK client at a local Anthropic-compatible llama-server
python3 claude-api-client.py --base-url http://127.0.0.1:8080 --api-key dummy --model local-model --port 9090
'''

#!/usr/bin/env python3
"""ClaudeServer - Streamlined Cloud Gateway

Hardware-independent Pyro5 service routing LLM, streaming, and multimodal
vision/video requests to the Anthropic Claude Messages API (anthropic SDK v2.x).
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
from io import BytesIO
from pathlib import Path
from typing import Generator

import anthropic
import numpy
from PIL import Image
import Pyro5.api
import soundfile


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
def getTotalRuntime(start: float, _message: str | None = None) -> str:
    minutes, seconds = divmod(time.time() - start, 60)
    if _message:
        return f"{_message} completed in {int(minutes)} minutes, {int(seconds):02d} seconds"
    return f"{int(minutes)} minutes and {int(seconds):02d} seconds"


def printTotalRuntime(start: float, _message: str | None = None) -> None:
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


def clear_console() -> None:
    os.system("cls" if os.name == "nt" else "clear")


# ---------------------------------------------------------------------------
# Media Processing Utility
# ---------------------------------------------------------------------------
class MediaServer:
    _tmp_media_dir = "/python/_tmp_media_dir"

    @staticmethod
    def process_incomming_wav(audio_payload, sample_rate: int) -> str:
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
# Core RPC Service (Anthropic Claude Gateway)
# ---------------------------------------------------------------------------
@Pyro5.api.expose
class ClaudeServer:
    _PIL_TO_MEDIA_TYPE = {
        "JPEG": "image/jpeg",
        "PNG": "image/png",
        "GIF": "image/gif",
        "WEBP": "image/webp",
    }

    @staticmethod
    def system_instruction(instructions) -> list[dict]:
        instructions = json.dumps(instructions, indent=2) if isinstance(instructions, dict) else instructions
        return [{"role": "developer", "content": instructions}]

    @staticmethod
    def user_message(prompt: str) -> dict:
        return {"role": "user", "content": prompt}

    @staticmethod
    def basic_message(instructions: str, prompt: str) -> list[dict]:
        return [
            {"role": "developer", "content": instructions},
            {"role": "user", "content": prompt},
        ]

    @staticmethod
    def get_text_content(response: dict) -> str:
        return str(response["choices"][0]["message"]["content"]).strip()

    @staticmethod
    def _extract_text(response) -> str:
        """Extracts text blocks from a Claude Message, skipping thinking blocks."""
        parts = [
            block.text
            for block in getattr(response, "content", [])
            if getattr(block, "type", None) == "text"
        ]
        return "".join(parts)

    @staticmethod
    def _unwrap_bytes(payload) -> bytes:
        """Normalizes Pyro5/Serpent-serialized or base64-wrapped byte payloads."""
        if isinstance(payload, dict):
            if "data" in payload:
                return (
                    base64.b64decode(payload["data"])
                    if isinstance(payload["data"], str)
                    else bytes(payload["data"])
                )
            import serpent
            return serpent.tobytes(payload)
        return bytes(payload)

    @classmethod
    def _build_image_block(cls, raw_bytes: bytes, force_media_type: str | None = None) -> dict:
        """Converts raw image bytes into a Claude base64 image content block."""
        if force_media_type:
            media_type = force_media_type
            encoded_bytes = raw_bytes
        else:
            img = Image.open(BytesIO(raw_bytes))
            fmt = (img.format or "").upper()
            if fmt in cls._PIL_TO_MEDIA_TYPE:
                media_type = cls._PIL_TO_MEDIA_TYPE[fmt]
                encoded_bytes = raw_bytes
            else:
                buf = BytesIO()
                img.convert("RGB").save(buf, format="PNG")
                media_type = "image/png"
                encoded_bytes = buf.getvalue()

        return {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": media_type,
                "data": base64.standard_b64encode(encoded_bytes).decode("ascii"),
            },
        }

    def __init__(
        self,
        model_name: str = "claude-sonnet-5-5",
        api_key: str | None = None,
        base_url: str | None = None,
        max_tokens: int = 4096,
        timeout: float = 600.0,
        max_retries: int = 2,
        workspace_id: str | None = None,
        verbose: bool = False,
    ):
        self.model_name = model_name
        self.max_tokens = int(max_tokens)
        self.verbose = verbose
        self.media = MediaServer()
        self.inference_lock = threading.Lock()

        resolved_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not resolved_key and not base_url:
            print("[WARN] ANTHROPIC_API_KEY not found in environment or --api-key!", file=sys.stderr)

        client_kwargs: dict = {
            "api_key": resolved_key,
            "timeout": float(timeout),
            "max_retries": int(max_retries),
        }
        if base_url:
            client_kwargs["base_url"] = base_url
        if workspace_id:
            client_kwargs["default_headers"] = {"anthropic-workspace-id": workspace_id}

        self.client = anthropic.Anthropic(**client_kwargs)

        endpoint = base_url or "https://api.anthropic.com"
        print(
            f"[SET-UP] ClaudeServer ready. Model: '{self.model_name}' "
            f"| Endpoint: {endpoint} | RPC: Pyro5"
        )

    def _format_messages_for_claude(self, messages) -> tuple[str | None, list[dict]]:
        """Converts OpenAI-formatted messages into Claude's top-level system + messages list."""
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except Exception:
                messages = [{"role": "user", "content": messages}]

        system_parts: list[str] = []
        formatted: list[dict] = []

        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")

            if role in ("system", "developer"):
                if isinstance(content, list):
                    text_parts = [
                        p.get("text", "")
                        for p in content
                        if isinstance(p, dict) and p.get("type") == "text"
                    ]
                    system_parts.append(" ".join(text_parts))
                else:
                    system_parts.append(str(content))
                continue

            claude_role = "assistant" if role == "assistant" else "user"

            if isinstance(content, list):
                blocks = []
                for part in content:
                    if not isinstance(part, dict):
                        blocks.append({"type": "text", "text": str(part)})
                        continue
                    ptype = part.get("type")
                    if ptype == "text":
                        blocks.append({"type": "text", "text": part.get("text", "")})
                    elif ptype == "image":
                        blocks.append(part)
                    elif ptype == "image_url":
                        url = part.get("image_url", {}).get("url", "")
                        if url.startswith("data:") and ";base64," in url:
                            header, b64_data = url.split(";base64,", 1)
                            media_type = header.replace("data:", "", 1)
                            blocks.append(
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": media_type,
                                        "data": b64_data,
                                    },
                                }
                            )
                        elif url:
                            blocks.append({"type": "image", "source": {"type": "url", "url": url}})
                claude_content = blocks if blocks else [{"type": "text", "text": ""}]
            else:
                claude_content = [{"type": "text", "text": str(content)}]

            # Merge consecutive turns with the same role (required by Claude Messages API)
            if formatted and formatted[-1]["role"] == claude_role:
                formatted[-1]["content"].extend(claude_content)
            else:
                formatted.append({"role": claude_role, "content": claude_content})

        # Ensure conversation starts with a user turn
        if not formatted:
            formatted.append({"role": "user", "content": [{"type": "text", "text": "Hello"}]})
        elif formatted[0]["role"] != "user":
            formatted.insert(0, {"role": "user", "content": [{"type": "text", "text": "Continue."}]})

        # Claude 4.6+ / 5.x models reject trailing assistant prefills with 400
        if formatted[-1]["role"] == "assistant":
            formatted.append({"role": "user", "content": [{"type": "text", "text": "Continue."}]})

        system_prompt = "\n\n".join(p for p in system_parts if p.strip()) or None
        return system_prompt, formatted

    def _build_request_kwargs(
        self,
        system_prompt: str | None,
        claude_messages: list[dict],
        max_new_tokens: int | None,
    ) -> dict:
        kwargs: dict = {
            "model": self.model_name,
            "max_tokens": int(max_new_tokens or self.max_tokens),
            "messages": claude_messages,
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        return kwargs

    @staticmethod
    def _wrap_openai_response(text_output: str, stop_reason: str | None = "end_turn") -> dict:
        """Preserves OpenAI/llama_cpp dictionary structure for downstream Pyro5 clients."""
        return {
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": text_output,
                    },
                    "finish_reason": "stop" if stop_reason in (None, "end_turn") else stop_reason,
                }
            ]
        }

    def inference(self, messages, max_new_tokens: int | None = None, debug: bool | None = None) -> str:
        res = self.inference_and_get_response_object(messages, max_new_tokens=max_new_tokens, debug=debug)
        return str(res["choices"][0]["message"]["content"]).strip()

    def inference_and_get_response_object(
        self,
        messages,
        max_new_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        debug: bool | None = None,
    ) -> dict:
        # temperature/top_p are kept in the signature for RPC compatibility,
        # but omitted from requests (removed in Claude API 2026-10-21 / SDK v2.x).
        is_debug = self.verbose if debug is None else debug
        if is_debug and (temperature is not None or top_p is not None):
            print("[WARN] temperature/top_p are ignored by Claude API version 2026-10-21.")

        try:
            system_prompt, claude_messages = self._format_messages_for_claude(messages)
            req_kwargs = self._build_request_kwargs(system_prompt, claude_messages, max_new_tokens)

            t_start = time.time()
            with self.inference_lock:
                response = self.client.messages.create(**req_kwargs)

            text_output = self._extract_text(response)

            if is_debug:
                printTotalRuntime(t_start, "Claude API inference")

            return self._wrap_openai_response(text_output, getattr(response, "stop_reason", None))
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Claude API inference failed: {e}") from e

    def stream_inference(
        self,
        messages,
        max_new_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        debug: bool | None = None,
    ) -> Generator[str, None, None]:
        is_debug = self.verbose if debug is None else debug
        if is_debug and (temperature is not None or top_p is not None):
            print("[WARN] temperature/top_p are ignored by Claude API version 2026-10-21.")

        try:
            system_prompt, claude_messages = self._format_messages_for_claude(messages)
            req_kwargs = self._build_request_kwargs(system_prompt, claude_messages, max_new_tokens)

            with self.inference_lock:
                with self.client.messages.stream(**req_kwargs) as stream:
                    for text in stream.text_stream:
                        if text:
                            yield text
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Claude API stream_inference failed: {e}") from e

    def image_inference(self, prompt: str, image_bytes: bytes, max_new_tokens: int | None = None) -> dict:
        try:
            actual_bytes = self._unwrap_bytes(image_bytes)
            image_block = self._build_image_block(actual_bytes)
            req_kwargs = self._build_request_kwargs(
                system_prompt=None,
                claude_messages=[
                    {
                        "role": "user",
                        "content": [
                            image_block,
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
                max_new_tokens=max_new_tokens,
            )

            with self.inference_lock:
                response = self.client.messages.create(**req_kwargs)

            return self._wrap_openai_response(
                self._extract_text(response), getattr(response, "stop_reason", None)
            )
        except Exception as e:
            traceback.print_exc()
            raise RuntimeError(f"Claude API image_inference failed: {e}") from e

    def video_inference(
        self,
        prompt: str,
        motion_jpeg: bytes | None = None,
        max_frames: int = 15,
        max_new_tokens: int | None = None,
    ) -> dict:
        t_start = time.time()
        if isinstance(prompt, (bytes, bytearray, dict)) and (motion_jpeg is None or isinstance(motion_jpeg, str)):
            prompt, motion_jpeg = str(motion_jpeg), prompt

        raw_mjpeg = self._unwrap_bytes(motion_jpeg)
        raw_splits = raw_mjpeg.split(b"\xff\xd8")
        frames = [b"\xff\xd8" + part for idx, part in enumerate(raw_splits) if idx > 0 and len(part) > 0]
        if not frames:
            raise ValueError("No valid JPEG frames found in motion_jpeg buffer.")

        total_frames = len(frames)
        if total_frames > max_frames:
            step = total_frames / max_frames
            sampled_frames = [frames[int(i * step)] for i in range(max_frames)]
        else:
            sampled_frames = frames

        content_blocks = [
            self._build_image_block(frame, force_media_type="image/jpeg") for frame in sampled_frames
        ]
        content_blocks.append({"type": "text", "text": prompt})

        req_kwargs = self._build_request_kwargs(
            system_prompt=None,
            claude_messages=[{"role": "user", "content": content_blocks}],
            max_new_tokens=max_new_tokens,
        )

        with self.inference_lock:
            response = self.client.messages.create(**req_kwargs)

        if self.verbose:
            printTotalRuntime(t_start, f"Claude video_inference ({len(sampled_frames)} frames)")

        return self._wrap_openai_response(
            self._extract_text(response), getattr(response, "stop_reason", None)
        )

    def audio_inference(
        self,
        prompt: str,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype,
        source_numpy_ndarray_shape,
        temperature: float | None = None,
    ):
        raise NotImplementedError(
            "The Anthropic Claude Messages API does not accept raw audio payloads natively. "
            "Transcribe the audio buffer locally (e.g., via RealtimeSTT / Whisper) first, "
            "then call inference() or stream_inference() with the transcript."
        )

    def audio_input_inference(
        self,
        messages,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype,
        source_numpy_ndarray_shape,
        return_full_response: bool = False,
    ):
        raise NotImplementedError(
            "The Anthropic Claude Messages API does not accept raw audio payloads natively. "
            "Transcribe the audio buffer locally first and append the text to messages before "
            "calling inference()."
        )

    def close(self) -> None:
        self.client.close()


# ---------------------------------------------------------------------------
# CLI Argument Parsing
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Anthropic Claude Pyro5 Gateway Server")

    # Claude API parameters
    parser.add_argument(
        "-k", "--api-key",
        type=str,
        default=None,
        help="Anthropic API key (defaults to ANTHROPIC_API_KEY environment variable)",
    )
    parser.add_argument(
        "-m", "--model",
        type=str,
        default="claude-sonnet-5-5",
        help="Claude model ID (default: claude-sonnet-5-5; e.g. claude-opus-5-5, claude-haiku-5-5, claude-fable-5-2)",
    )
    parser.add_argument(
        "-mxt", "--max-tokens", "--max_new_tokens",
        dest="max_tokens",
        type=int,
        default=4096,
        help="Max output tokens (default: 4096; includes adaptive thinking tokens on Claude 5.x)",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Override Anthropic API base URL (e.g., for proxies or local Anthropic-compatible servers)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="HTTP request timeout in seconds (default: 600.0)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=2,
        help="Maximum SDK retries for transient errors (default: 2)",
    )
    parser.add_argument(
        "--workspace-id",
        type=str,
        default=None,
        help="Optional anthropic-workspace-id header for multi-workspace credentials",
    )
    parser.add_argument(
        "--instruction-path",
        type=str,
        default=None,
        help="Optional path to a system instruction file used for the startup handshake test",
    )

    # Pyro5 Daemon parameters (replaces config.json)
    parser.add_argument(
        "--host",
        type=str,
        default="0.0.0.0",
        help="Pyro5 bind host (default: 0.0.0.0)",
    )
    parser.add_argument(
        "-p", "--port",
        type=int,
        default=9090,
        help="Pyro5 daemon port (default: 9090)",
    )
    parser.add_argument(
        "-n", "--server-name",
        type=str,
        default="claude.server",
        help="Pyro5 registered objectId (default: claude.server)",
    )
    parser.add_argument(
        "-d", "--verbose",
        action="store_true",
        help="Enable verbose diagnostics",
    )

    return parser.parse_args()


# ---------------------------------------------------------------------------
# Daemon Entry Point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    try:
        args = parse_args()
    except Exception as e:
        print(f"error parsing arguments: {e}", file=sys.stderr)
        sys.exit(1)

    clear_console()

    model = ClaudeServer(
        model_name=args.model,
        api_key=args.api_key,
        base_url=args.base_url,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
        max_retries=args.max_retries,
        workspace_id=args.workspace_id,
        verbose=args.verbose,
    )

    # Optional initial gateway handshake verification
    if args.instruction_path and Path(args.instruction_path).exists():
        system_instructions = Path(args.instruction_path).read_text().strip()
        system_instructions = system_instructions.replace("@_max_new_tokens", str(args.max_tokens))
        init_prompts = ["State your designation, the current time and date please."]

        for init_prompt in init_prompts:
            payload = ClaudeServer.basic_message(system_instructions, init_prompt)
            print(f'user: "{init_prompt}"')

            _inference_time = time.time()
            for word in model.stream_inference(payload, max_new_tokens=args.max_tokens):
                print(word, end="", flush=True)
            print()
            printTotalRuntime(_inference_time, "[INIT HANDSHAKE]")

    daemon = Pyro5.api.Daemon(host=args.host, port=args.port)
    daemon_uri = (
        str(daemon.register(obj_or_class=model, objectId=args.server_name))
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