#!/usr/bin/env python
import os
import sys
import time
import base64
from contextlib import contextmanager

import Pyro5.api

MAX_N_CTX_SIZE: int = 128_000
_init_time = time.time()


@contextmanager
def silence_native_output():
    """Context manager to force suppress low-level C++ stdout/stderr streams."""
    # Open null destination
    null_fds = [os.open(os.devnull, os.O_WRONLY) for _ in range(2)]
    # Save duplicates of current true stdout/stderr descriptors
    save_fds = [os.dup(1), os.dup(2)]
    try:
        # Overwrite real system descriptors with null target
        os.dup2(null_fds[0], 1)
        os.dup2(null_fds[1], 2)
        yield
    finally:
        # Re-attach and clean up standard streams when exiting context block
        os.dup2(save_fds[0], 1)
        os.dup2(save_fds[1], 2)
        for fd in null_fds + save_fds:
            os.close(fd)

@Pyro5.api.expose
class IntelOptimizedModel:

    def __init__(self, gguf_path: str, mmproj_path: str, use_amx: bool, use_idp: bool, n_ctx: int):
        print("[INIT] Verifying hardware instruction set architecture bindings...")
        IntelOptimizedModel.check_intel_environment()
        self.gguf_path = gguf_path
        self.mmproj_path = mmproj_path

        # 1. Environment Tuning for Intel Architectures
        if use_idp:
            os.environ["OMP_NUM_THREADS"] = "1"
            os.environ["MKL_NUM_THREADS"] = "1"
            os.environ["OPENBLAS_NUM_THREADS"] = "1"
            os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
            os.environ["NUMEXPR_NUM_THREADS"] = "1"

        if use_amx:
            os.environ["ONEDNN_MAX_CPU_ISA"] = "AVX512_CORE_AMX"
        else:
            os.environ["ONEDNN_MAX_CPU_ISA"] = "AVX2"

        try:
            print("[INIT] Binding low-level Ctypes links to llama_cpp library...")
            from llama_cpp import Llama
            from llama_cpp.llama_chat_format import Gemma4ChatHandler
        except ImportError:
            print("[CRITICAL] Dependency library 'llama-cpp-python' missing or uncompiled.")
            sys.exit(1)

        print("[INIT] Loading Multimodal Projector Handler weights into system arena...")
        self.chat_handler = Gemma4ChatHandler(
            clip_model_path=mmproj_path,
            verbose=False
        )

        print(f"[INIT] Mapping text token tensors from GGUF path: {os.path.basename(gguf_path)}")
        start_load = time.perf_counter()
        with silence_native_output():
            self.model = Llama(
                model_path=gguf_path,
                chat_handler=self.chat_handler,
                n_ctx=n_ctx,
                n_threads=6,  # Core i7 Optimization
                n_batch=2048,
                n_ubatch=512,
                verbose=True,
                embedding=False,
                logits_all=False,
                offload_kqv=False,
                cache_capacity=1024 * 1024 * 1024,

                # === CRITICAL KV-CACHE CONFIGURATIONS ===
                flash_attn=True  # Activates native Prefix Caching
            )
            '''
            # 2. Main Llama Core instantiation with macro-batch structural extensions
            self.model = Llama(
                model_path=gguf_path,
                chat_handler=self.chat_handler,
                n_ctx=n_ctx,
                #n_threads=6,  # Lock execution steps to native Core i7 physical limits
                n_batch=2048,  # Safe buffer to prevent multimodal input array stalls
                n_ubatch=1024,  # Slices heavy ingestion cycles into micro-chunks
                verbose=True,  # Exposes backend logs straight to the terminal frame
                embedding=True,  # Disable unused tensor overhead allocations
                cache_capacity= 3 * 1073741824  # Allocate a 256MB internal KV cache arena in RAM
            )
            '''
        load_duration = time.perf_counter() - start_load
        print(f"[INIT] Model compilation layer stabilized in {load_duration:.2f} seconds.")

    @staticmethod
    def check_intel_environment() -> None:
        try:
            import numpy as np
            if hasattr(np.__config__, 'get_info'):
                config_str = str(np.__config__.get_info("backend_info")) + str(np.__config__.get_info("mkl"))
            else:
                config_str = str(np.__config__.__dict__)
            if "mkl" in config_str.lower() or "intel" in config_str.lower():
                print("[INFO] Intel optimizations confirmed active.")
        except Exception as e:
            print(f"[WARNING] Diagnostic trace skipped: {e}")

    def query_model(self, messages, max_tokens: int, temperature: float = 0.085, top_p: float = 0.9,
                    stream: bool = False):
        with silence_native_output():
            return self.model.create_chat_completion(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                stop=["User:"],  # Standard baseline safety stop token boundary
                stream=stream
            )

    def inference(self, messages, max_new_tokens: int):
        """Dedicated text-only inference processing route."""
        response = self.query_model(messages, max_new_tokens)

        # Defensive Type Parsing strategy
        if isinstance(response, dict) and "choices" in response:
            return response["choices"][0]["message"]["content"].strip()
        elif isinstance(response, list):
            return response[0]["choices"][0]["message"]["content"].strip()
        else:
            return str(response).strip()

    def inference_and_get_response_object(self, messages, max_new_tokens: int): return  self.query_model(messages, max_new_tokens)

    def inference_audio(self, audio_path: str, prompt_text: str, max_new_tokens: int, system_instructions: str = None):
        """
        Dedicated Audio Multimodal inference handler.
        Bypasses local file down-loader limits by reading audio directly into
        an inline Base64 Data URI sequence format.
        """
        if not os.path.exists(audio_path):
            raise FileNotFoundError(f"Target track missing at specific descriptor index: {audio_path}")

        # Enforce highly reliable default instructions if fallback state targets aren't defined
        if system_instructions is None:
            system_instructions = (
                "Your name is eve. You are an AI that only answers questions when your name appears in the transcribed audio, if not, you only output 'ignored' without explanations."
                #"You are a professional automated speech transcription system. "
                #"Output exactly what is heard in the audio file without commentary."
            )

        # Ingest and translate local track into Base64 format string
        with open(audio_path, "rb") as audio_file:
            encoded_string = base64.b64encode(audio_file.read()).decode("utf-8")

        # Build strict valid multimodal context layout targeting the internal wrapper
        data_uri = f"data:audio/wav;base64,{encoded_string}"

        # Build OpenAI-Compatible multimodal message payload schema
        messages = [
            {
                "role": "system",
                "content": system_instructions
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"read system_instructions before {prompt_text}"
                    },
                    {
                        # Binds clean to the image data tracker parsing loop inside Gemma4ChatHandler
                        "type": "image_url",
                        "image_url": {
                            "url": data_uri
                        }
                    }
                ]
            }
        ]

        response = self.query_model(messages, max_new_tokens)

        # CRITICAL FIX: Safe structured extraction for low-level handler returns
        if isinstance(response, dict) and "choices" in response:
            return response["choices"][0]["message"]["content"].strip()
        elif isinstance(response, list) or hasattr(response, '__getitem__'):
            try:
                # If wrapped as a raw completion list object array
                return response[0]["choices"][0]["message"]["content"].strip()
            except (KeyError, TypeError):
                try:
                    return response["choices"][0]["text"].strip()
                except Exception:
                    pass
        return str(response).strip()

    def stream(self, messages, max_tokens: int):
        return self.query_model(messages, max_tokens, True)



