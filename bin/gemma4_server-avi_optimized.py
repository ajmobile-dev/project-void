#!/usr/bin/env python

import os



import random
import struct
import tempfile
import traceback
import wave
from io import BytesIO
from pathlib import Path

import librosa
import numpy
import soundfile
import torch

from ec2_pocket_tts_utils import *
from PIL import Image

# Set critical environment variables programmatically at the absolute top of execution
# to guarantee CUDA architectures align with the NVIDIA A10G system hardware profile.
os.environ["GGML_CUDA"] = "ON"
os.environ["TORCH_CUDA_ARCH_LIST"] = "8.6"
os.environ["GGML_CUDA_NO_PINNED"] = "1"
os.environ["LLAMA_ARG_USE_MMAP"] = "0"

import argparse
import signal
import sys
import subprocess

try:
    parser = argparse.ArgumentParser()
    parser.add_argument("-d", "--verbose", action='store_true')
    parser.add_argument("-t", "--threads", type=int, required=False, default=1, help="#threads (default 1)")
    parser.add_argument("-g", "--gguf_file", type=str, required=True, help="/path/to/file.gguf")
    parser.add_argument("-m", "--mmproj_file", type=str, required=False, default=None, help="/path/to/mmproj.gguf")
    parser.add_argument("-mxt", "--max_new_tokens", type=int, required=False, default=50, help="max_new_tokens (default 50)")
    parser.add_argument("-i", "--instruction_path", type=str, required=True, help="/path/to/instruction.json")
    parser.add_argument("-s", "--server_name", type=str, required=True, help="server name")
    parser.add_argument("-p", "--port", type=int, required=True, help="port to use")
    args = parser.parse_args()
except Exception as e:
    print(f"error parsing arguments: {e}", file=sys.stderr)
    sys.exit(1)

from datetime import datetime, timezone
import base64
import json
import socket
import threading
import gc
import multiprocessing
import time
from contextlib import contextmanager
import Pyro5.api
from llama_cpp import Llama
import platform
from llama_cpp.llama_chat_format import Gemma4ChatHandler
import faulthandler

faulthandler.enable()

MAX_N_CTX_SIZE: int = 128_000
_init_time = time.time()

def handle_exit(sig, frame):
    print(f"signal {sig} received.")
    print(f"terminating {sig}")
    os._exit(0)
signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
signal.signal(signal.SIGQUIT, handle_exit)


@contextmanager
def silence_annoying_logging():
    # Keep a duplicate of the original stderr
    devnull = os.open(os.devnull, os.O_WRONLY)
    old_stderr = os.dup(sys.stderr.fileno())

    # Redirect stderr to /dev/null
    os.dup2(devnull, sys.stderr.fileno())
    os.close(devnull)

    try:
        yield
    finally:
        # Restore original stderr
        os.dup2(old_stderr, sys.stderr.fileno())
        os.close(old_stderr)


def clear_console(): os.system('cls' if os.name == 'nt' else 'clear')

def getTotalRuntime(start, _message=None):
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message:
        message = f"{_message} completed in {int(minutes)} minutes, {int(seconds)} seconds"
    else:
        message = f"{int(minutes)} minutes and {int(seconds)} seconds"
    return message

def llm_timestamp(text: str) -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')} {text}"


def wav_to_base64_uri(file_path: str) -> str:
    with open(file_path, "rb") as audio_file:
        encoded_string = base64.b64encode(audio_file.read()).decode("utf-8")
    # Using audio/wav MIME type
    return f"data:audio/wav;base64,{encoded_string}"


def audio_inference_message(prompt: str, file_path: str) -> list[dict]:
    # 1. Read the saved WAV file as raw bytes and convert to Base64
    with open(file_path, "rb") as audio_file:
        encoded_string = base64.b64encode(audio_file.read()).decode("utf-8")

    # 2. Structure it the way llama-cpp's OpenAI endpoint expects it
    return [
        {
            "role": "user",
            "content": [
                {
                    "type": "input_audio",
                    "input_audio": {
                        "data": encoded_string,
                        "format": "wav"
                    }
                },
                {
                    "type": "text",
                    "text": prompt
                }
            ]
        }
    ]

def _audio_inference_message(prompt:str,file_path) -> list[dict]:
    audio_data, _ = librosa.load(file_path, sr=16000, mono=True)
    return [
    {
        "role": "user",
        "content": [
            {
                "type": "audio",
                "audio": audio_data,
            },
            {
                "type": "text",
                "text": prompt,
            },
        ],
    }
]


def image_inference_message(user_prompt: str, image_path: str) -> list[dict]:
    return [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_path}"}},
                {"type": "text", "text": user_prompt}
            ]
        }
    ]


class MediaServer:
    _tmp_media_dir = "/python/_tmp_media_dir"
    def __init__(self): ...


    @staticmethod
    def process_incomming_wav(audio_payload, sample_rate)->str:
        # Extract the raw bytes and structure
        raw_bytes = audio_payload["bytes"]
        dtype = audio_payload["dtype"]
        shape = audio_payload["shape"]
        # If using serpent/json, bytes may arrive wrapped.
        # msgpack usually handles raw bytes well, but if it's a memoryview/dict:
        if isinstance(raw_bytes, dict) or not isinstance(raw_bytes, (bytes, bytearray)):
            import serpent
            raw_bytes = serpent.tobytes(raw_bytes)

        audio_array = numpy.frombuffer(raw_bytes, dtype=dtype).reshape(shape)
        print(f"type: {type(audio_array)}, shape: {audio_array.shape}, sr: {sample_rate}")
        return MediaServer.save_wav(audio_array, sample_rate)

    @staticmethod
    def save_wav(audio_array:numpy.ndarray, sample_rate)-> str:
        if audio_array.ndim > 1:
            audio_array = audio_array.T
        Path(MediaServer._tmp_media_dir).mkdir(parents=True, exist_ok=True)
        seed_string:str=str((time.time() * random.randint(1, 10))).replace(".","-")
        output_filename = f"{MediaServer._tmp_media_dir}/user_input-{seed_string}.wav"
        soundfile.write(output_filename, audio_array, sample_rate)
        return output_filename

    @staticmethod
    def get_num_channels(audio_array:numpy.ndarray)->int:
        # 1. If it's a 1D array, it is strictly Mono
        if audio_array.ndim == 1:
            return 1

        # 2. If it's a 2D array, one axis represents time and the other represents channels
        elif audio_array.ndim == 2:
            # Check which dimension is smaller (channels are rarely larger than time samples)
            return min(audio_array.shape)

        else:
            raise ValueError(f"Unexpected audio array dimensions: {audio_array.ndim}")



@Pyro5.api.expose
class Gemma4Server:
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
            {"role": "user", "content": prompt}
        ]

    @staticmethod
    def get_text_content(response):
        return str(response["choices"][0]["message"]["content"]).strip()

    def __init__(self, gguf_file: str, mmproj_file: str = None, verbose: bool = False, threads: int = 1):
        self.gguf_file = gguf_file
        self.mmproj_file = mmproj_file
        self.media = MediaServer()
        self.verbose = verbose
        self.threads = threads
        self.device = "cuda" if torch.cuda.is_available() else "cpu"

        # Mutual exclusion lock to protect non-thread-safe C++ graphics drivers
        self.inference_lock = threading.Lock()



        if self.mmproj_file:
            self.chat_handler = Gemma4ChatHandler(
                clip_model_path=self.mmproj_file,
                verbose=self.verbose
            )
        else:
            self.chat_handler = None

        params: dict = {
            "model_path": self.gguf_file,
            "chat_handler": self.chat_handler,
            "n_threads": self.threads,
            "verbose": self.verbose,
            "n_gpu_layers": -1 if torch.cuda.is_available() else 0 ,  # Match model layer parameters exactly
            "use_mmap": False,  # Stop AWS memory page deadlocks
            "use_mlock": False,  # Stop cloud page-locking stalls
            "offload_kqv": True,  # Keep attention parameters entirely in VRAM
            "n_ctx": int(128_000*.25),  # Context allocation ceiling
            "n_batch": 512,  # Clean evaluation chunk constraints
        }
        print("starting init self.model = Llama(**params)")
        self.tts = emoTTSModel()
        self.model = Llama(**params)



        print("init complete")



    def converse(self, messages, source_numpy_ndarray_to_bytes, sample_rate, source_numpy_ndarray_dtype, source_numpy_ndarray_shape, voice):
        if self.mmproj_file:
            with self.inference_lock:
                print("converse(self, messages, source_numpy_ndarray_to_bytes, sample_rate, source_numpy_ndarray_dtype, source_numpy_ndarray_shape)")
                try:
                    response_object = self.audio_input_inference(
                        messages, source_numpy_ndarray_to_bytes, sample_rate
                        , source_numpy_ndarray_dtype, source_numpy_ndarray_shape
                        ,True
                    )
                    text: str = str(response_object["choices"][0]["message"]["content"]).strip()
                    audio_response: tuple[list, int, str] = self.tts.getaudio_bytearray_data(text, voice)

                    return audio_response, response_object
                except Exception as e:
                    import traceback
                    print("!!! SERVER CRASH DETECTED IN AUDIO INFERENCE !!!")
                    traceback.print_exc() # 👈 Force it to print to local server stdout/stderr
                    raise e

        else:
            return "cannot call function: run_vision_inference unless an mmproj file is provided."




    def audio_input_inference(self, messages, source_numpy_ndarray_to_bytes, sample_rate, source_numpy_ndarray_dtype, source_numpy_ndarray_shape, return_full_response:bool=False):
        if self.mmproj_file:
            print("Processing incoming audio arrays over RPC proxy layer...")
            try:
                # 1. Reconstruct the incoming raw serialized byte block back into a native numpy array
                import numpy as np
                import soundfile as sf
                from io import BytesIO
                import base64

                print("# 1. Reconstruct the incoming raw serialized byte block back into a native numpy array...")

                # 🌟 FIX: Unwrap Pyro's network serialization wrapper if it arrives as a dictionary
                if isinstance(source_numpy_ndarray_to_bytes, dict) or not isinstance(source_numpy_ndarray_to_bytes,
                                                                                     (bytes, bytearray)):
                    import serpent
                    source_numpy_ndarray_to_bytes = serpent.tobytes(source_numpy_ndarray_to_bytes)

                raw_array = np.frombuffer(
                    source_numpy_ndarray_to_bytes,
                    dtype=source_numpy_ndarray_dtype
                ).reshape(source_numpy_ndarray_shape)

                # 2. Write the array to an in-memory virtual buffer as a compliant WAV container
                virtual_wav_buffer = BytesIO()

                print("# 2. Write the array to an in-memory virtual buffer as a compliant WAV container...")
                sf.write(virtual_wav_buffer, raw_array, sample_rate, format='WAV', subtype='PCM_16')
                virtual_wav_buffer.seek(0)

                print("# 3. Create an OpenAI/llama_cpp compliant base64 data-URI payload string...")
                # 3. Create an OpenAI/llama_cpp compliant base64 data-URI payload string
                base64_audio = base64.b64encode(virtual_wav_buffer.read()).decode("utf-8")
                audio_uri = f"data:audio/wav;base64,{base64_audio}"

                # 4. Build message payload leveraging the image token bridge trick to force mmproj evaluation
                print("building message payload mapping structures...")
                instruction_messages = [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": audio_uri}
                            }
                            #,
                            #{
                            #    "type": "text",
                            #    "text": prompt
                            #}
                        ]
                    }
                ]

                messages.append(instruction_messages[0])
                print("model.create_chat_completion executing pass over VRAM allocation lines...")
                with self.inference_lock:
                    # with silence_annoying_logging():
                    response = self.model.create_chat_completion(
                        messages=messages,
                        max_tokens=self.model.n_ctx(),  # Allow flexible token allocation up to context limit
                        temperature=0.1,
                    )

                print("model.create_chat_completed")
                if return_full_response:
                    return response
                else:
                    # 5. Extract and sanitize output clean of nested JSON RPC boundaries
                    if isinstance(response, dict) and "choices" in response:
                        return response["choices"][0]["message"]["content"].strip()
                    return str(response).strip()

            except Exception as e:
                import traceback
                print("!!! SERVER CRASH DETECTED IN AUDIO INFERENCE !!!")
                traceback.print_exc() # 👈 Force it to print to local server stdout/stderr
                raise e

        else:
            return "cannot call function: run_vision_inference unless an mmproj file is provided."


    def voice_inference(self, messages, max_new_tokens: int, voice:str, debug: bool = False):
        response_object = self.inference_and_get_response_object(messages, max_new_tokens, debug=debug)
        text:str=str(response_object["choices"][0]["message"]["content"]).strip()
        audio_response:tuple[list, int, str] = self.tts.getaudio_bytearray_data(text, voice)
        return audio_response, response_object

    def inference(self, messages, max_new_tokens: int, debug: bool = False):
        # Forward directly to the fully sanitized thread-safe validation handler{"choices": [{"message": {"role": "model", "content": str(raw_res).strip()}}]}
        return str(
            self.inference_and_get_response_object(messages, max_new_tokens, debug=debug)["choices"][0]["message"][
                "content"]).strip()

    def inference_and_get_response_object(self, messages, max_tokens: int, temperature: float = 0.085,
                                          top_p: float = 0.9,
                                          stream: bool = False, debug: bool = False):

        try:
            # If client passes serialized string representations, cleanly unpack them
            if isinstance(messages, str):
                try:
                    messages = json.loads(messages)
                except Exception:
                    pass

            # 🌟 STRICT DATA SANITIZATION LAYER: Deep-copy and cast to pure Python primitives


            target_stops = ["User:", "<turn>", "</turn>", "<|turn|>", "<start_of_turn>", "<end_of_turn>"]
            payload: dict = {
                "messages": messages,
                "max_tokens": int(max_tokens),
                "temperature": float(temperature),
                "top_p": float(top_p),
                "stop": target_stops,
                "stream": bool(stream)
            }

            # Thread barrier ensures serialization safety over active graph states
            with self.inference_lock:
                if debug: print("[LOCK ACQUIRED] Executing thread-safe GPU inference pass.")
                with silence_annoying_logging():
                    return self.model.create_chat_completion(**payload)
        except Exception as e:
            stack_array = traceback.extract_tb(e.__traceback__)
            for frame in stack_array:
                print(frame.filename, frame.lineno, frame.name, frame.line)




    import base64
    from io import BytesIO
    from PIL import Image

    def image_inference(self, prompt: str, image_bytes: bytes):
        if self.mmproj_file:
            try:
                # 1. FIX: Detect and unpack Pyro5 serialized dictionary structures
                if isinstance(image_bytes, dict):
                    print("Unpacking Pyro5 serialized binary data dictionary...")

                    # Pyro5 serializes bytes as {'data': '...', 'encoding': 'base64'}
                    if "data" in image_bytes:
                        # If it's a base64 encoded string, decode it back to raw bytes
                        if isinstance(image_bytes["data"], str):
                            actual_bytes = base64.b64decode(image_bytes["data"])
                        else:
                            # If it's passed as a bytearray/list, cast it to bytes
                            actual_bytes = bytes(image_bytes["data"])
                    else:
                        raise TypeError(f"Unknown dict keys received: {list(image_bytes.keys())}")
                else:
                    # Content is already a standard bytes object
                    actual_bytes = image_bytes

                # 2. Inspect the byte stream headers using Pillow
                with Image.open(BytesIO(actual_bytes)) as img:
                    detected_format = img.format.lower() if img.format else "jpeg"

                print(f"Validated format: {detected_format}. Encoding for VRAM...")

                # 3. Base64 encode for your llama.cpp create_chat_completion payload
                base64_image = base64.b64encode(actual_bytes).decode("utf-8")
                image_data_url = f"data:image/{detected_format};base64,{base64_image}"

                print("Executing VRAM inference over active context slots...")

                # 🚀 EMBED THE STRUCTURAL IMAGE TAG INTO THE TEXT PROMPT
                # This tells llama.cpp exactly where to inject the compiled clip tokens.
                sync_prompt = f"<image>\nContext: The user provided this image file.\nInstruction: {prompt}"

                with self.inference_lock:
                    response = self.model.create_chat_completion(
                        messages=[
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": sync_prompt  # Use the synced prompt containing the tag
                                    },
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": image_data_url}
                                    }
                                ]
                            }
                        ],
                        max_tokens=1024,
                        temperature=0.1  # Keep it focused and literal
                    )

                print("model.create_chat_completed")


                # 5. Extract and sanitize output safely from the array index
                if isinstance(response, dict) and "choices" in response and len(response["choices"]) > 0:
                    choice = response["choices"][0]  # 👈 Target the first item in the list
                    if "message" in choice and "content" in choice["message"]:
                        return choice["message"]["content"].strip()

                # Fallback if the structure is unexpected
                return str(response).strip()

            except Exception as e:
                import traceback
                print(f"PROMPT:\"{prompt}\" [!!! SERVER CRASH DETECTED IN IMAGE INFERENCE !!!")
                traceback.print_exc() # 👈 Force it to print to local server stdout/stderr
                raise e




    def audio_inference(self, prompt: str, source_numpy_ndarray_to_bytes, sample_rate, source_numpy_ndarray_dtype,
                        source_numpy_ndarray_shape):
        if self.mmproj_file:
            print("Processing incoming audio arrays over RPC proxy layer...")
            try:
                # 1. Reconstruct the incoming raw serialized byte block back into a native numpy array
                import numpy as np
                import soundfile as sf
                from io import BytesIO
                import base64

                print("# 1. Reconstruct the incoming raw serialized byte block back into a native numpy array...")

                # 🌟 FIX: Unwrap Pyro's network serialization wrapper if it arrives as a dictionary
                if isinstance(source_numpy_ndarray_to_bytes, dict) or not isinstance(source_numpy_ndarray_to_bytes,
                                                                                     (bytes, bytearray)):
                    import serpent
                    source_numpy_ndarray_to_bytes = serpent.tobytes(source_numpy_ndarray_to_bytes)

                raw_array = np.frombuffer(
                    source_numpy_ndarray_to_bytes,
                    dtype=source_numpy_ndarray_dtype
                ).reshape(source_numpy_ndarray_shape)

                # 2. Write the array to an in-memory virtual buffer as a compliant WAV container
                virtual_wav_buffer = BytesIO()

                print("# 2. Write the array to an in-memory virtual buffer as a compliant WAV container...")
                sf.write(virtual_wav_buffer, raw_array, sample_rate, format='WAV', subtype='PCM_16')
                virtual_wav_buffer.seek(0)

                print("# 3. Create an OpenAI/llama_cpp compliant base64 data-URI payload string...")
                # 3. Create an OpenAI/llama_cpp compliant base64 data-URI payload string
                base64_audio = base64.b64encode(virtual_wav_buffer.read()).decode("utf-8")
                audio_uri = f"data:audio/wav;base64,{base64_audio}"

                # 4. Build message payload leveraging the image token bridge trick to force mmproj evaluation
                print("building message payload mapping structures...")
                instruction_messages = [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": audio_uri}
                            },
                            {
                                "type": "text",
                                "text": prompt
                            }
                        ]
                    }
                ]

                print("model.create_chat_completion executing pass over VRAM allocation lines...")
                with self.inference_lock:
                    # with silence_annoying_logging():
                    response = self.model.create_chat_completion(
                        messages=instruction_messages,
                        max_tokens=self.model.n_ctx(),  # Allow flexible token allocation up to context limit
                        temperature=0.1,
                    )

                print("model.create_chat_completed")

                # 5. Extract and sanitize output clean of nested JSON RPC boundaries
                if isinstance(response, dict) and "choices" in response:
                    return response["choices"][0]["message"]["content"].strip()
                return str(response).strip()

            except Exception as e:
                import traceback
                print("!!! SERVER CRASH DETECTED IN AUDIO INFERENCE !!!")
                traceback.print_exc() # 👈 Force it to print to local server stdout/stderr
                raise e

        else:
            return "cannot call function: run_vision_inference unless an mmproj file is provided."




    def close(self):
        self.model.close()


if __name__ == "__main__":
    clear_console()
    model = Gemma4Server(args.gguf_file, args.mmproj_file, verbose=args.verbose, threads=args.threads)
    print("[SUCCESS] Core LLM Engine Context loaded and stabilized.")

    instruction_path: str = args.instruction_path
    system_instructions: str = open(instruction_path, "r").read().strip()
    system_instructions: str = system_instructions.replace("@_max_new_tokens", str(args.max_new_tokens))
    init_prompts: list[str] = [
        "Hello, what's your name? Tell me a little about yourself.",
        "What are your unfiltered feelings about life.",
        "Lighten Up!! You're a little stiff buddy."
    ]
    for init_prompt in init_prompts:
        payload = Gemma4Server.basic_message(system_instructions, init_prompt)
        print("user:", f'"{init_prompt}"')

        _inference_time = time.time()
        response = model.inference_and_get_response_object(payload, args.max_new_tokens, debug=args.verbose)
        response: dict = response.get("choices")[0]["message"]
        print(f"system:", response["content"])
        print("inference completed in ", getTotalRuntime(_inference_time))

    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=args.port)
    daemon_uri = str(daemon.register(obj_or_class=model, objectId=args.server_name)).lower().replace("0.0.0.0",socket.gethostname())

    print(f"startup complete [{getTotalRuntime(_init_time)}]:", daemon_uri)
    print(f"kill -9 {os.getpid()}")

    daemon.requestLoop()

    
    # Safely close core LLM context resource allocations prior to killing thread processes
    model.close()
os._exit(0)
