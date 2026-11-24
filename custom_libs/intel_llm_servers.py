#!/usr/bin/env python

from delores_paths import document
import contextlib
import sys
import os
from inference_utils import *
import ggml

___DEBUG_ENABLED__:bool=False

context_window_size: int = 128_000
classify_instructions_path = document("statement_type_classifier.instructions")



def toggle_debug()->bool:
    global ___DEBUG_ENABLED__
    ___DEBUG_ENABLED__ = not ___DEBUG_ENABLED__
    return ___DEBUG_ENABLED__

# NEW: Context manager to aggressively silence anything leaking out of Python libraries to stdout/stderr
@contextlib.contextmanager
def suppress_output():
    """Redirects stdout and stderr to devnull to mute uncatchable Jinja template logs."""
    # Open devnull
    with open(os.devnull, 'w') as devnull:
        # Save real references
        old_stdout = sys.stdout
        old_stderr = sys.stderr
        try:
            # Swap them out globally for the duration of the block
            sys.stdout = devnull
            sys.stderr = devnull
            yield
        finally:
            # Always restore back to normal safely
            sys.stdout = old_stdout
            sys.stderr = old_stderr


#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################
def silent_log_callback(level, message, user_data): pass


log_callback = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)(silent_log_callback)
llama_cpp.llama_log_set(log_callback, ctypes.c_void_p())


#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################


@Pyro5.api.expose
class model_server(Llama):
    classifier_instructions: str = open(classify_instructions_path, "r").read().strip()

    class structuredResponse(BaseModel):
        statement: str = Field(description="Output for the user to see.")

    @staticmethod
    def statement_classifier_instructions(statement: str) -> str:
        return model_server.classifier_instructions.replace("@_statement", statement)

    def __init__(self, model_path: str, *args, **kwargs):
        """Initializes the native llama.cpp engine optimized for ThinkPad P70."""
        kwargs["n_ctx"] = kwargs.get("n_ctx", 4096)
        kwargs["n_threads"] = 4
        kwargs["n_batch"] = 512
        kwargs["flash_attn"] = True
        kwargs["type_k"] = 2
        kwargs["type_v"] = 2

        if ___DEBUG_ENABLED__: print(in_yellow(f"[*] Instantiating native llama.cpp execution graph on CPU..."))

        # Wrap the initialization sequence too, as Jinja compilation triggers here sometimes
        with suppress_output():
            super().__init__(model_path=model_path, *args, **kwargs)

        self.ram_cache = LlamaRAMCache(capacity_bytes=1024 * 1024 * 1024)
        self.set_cache(self.ram_cache)
        if ___DEBUG_ENABLED__: print(in_yellow("[+] Native AVX2 llama_cpp engine loaded successfully with 8-bit KV Caching and Flash Attention."))

    def shutdown(self):
        """Programmatic cleanup to free resources and explicitly close the session context"""
        try:
            self.close()
            if ___DEBUG_ENABLED__: print(in_yellow("[+] Native llama_cpp session instance closed successfully."))
        except Exception as e:
            if ___DEBUG_ENABLED__: print(in_yellow(f"[-] Warning during model shutdown cleanup: {e}"))

    def emo_inference(self, messages, temperature: float = 0.25):
        i = time.time()

        # Mute everything while llama-cpp-python builds its inner prompt template formatters
        with suppress_output():
            response = self.create_chat_completion(
                messages=messages,
                temperature=temperature,
                min_p=0.05,
                top_p=0.5,
                top_k=20,
                stop=["\n", "User:"]
            )
        printTotalRuntime(i)
        response_content = response["choices"][0]["message"]["content"].strip()
        return json.loads(response_content)

    def inference(self, messages, max_tokens: int = 100, temperature: float = 0.9) -> str:
        i = time.time()

        # Mute everything while llama-cpp-python builds its inner prompt template formatters
        with suppress_output():
            response = self.create_chat_completion(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                min_p=0.05,
                top_p=0.5,
                top_k=20,
                #stop=["\n", "User:"]
            )

        printTotalRuntime(i)
        return response["choices"][0]["message"]["content"].strip()


    def stream(self, messages, max_tokens:int):
        i = time.time()
        with suppress_output():
            response_stream = self.create_chat_completion(
                stream=True
                ,messages=messages
                #,max_tokens=max_tokens
                #,temperature = 0.09
                #,min_p = 0.05
                #,top_p = 0.5
                #,top_k = 20
                #, stop=["User:"]
            )
            for block in response_stream:
                delta = block["choices"][0]["delta"]
                print(delta)
                if "content" in delta: yield delta["content"]

        printTotalRuntime(i)

    def text_inference(self, text: str, max_tokens: int = 100, temperature: float = 0.25):
        with suppress_output():
            response = self.create_completion(
                prompt=text,
                #max_tokens=max_tokens,
                temperature=temperature
            )
        return response["choices"][0]["text"].strip()

    def classify_statement(self, statement: str):
        with suppress_output():
            response = self.create_completion(
                prompt=model_server.statement_classifier_instructions(statement),
                #max_tokens=4,
                temperature=0.0,
                echo=False
            )
        return response["choices"][0]["text"].strip()
