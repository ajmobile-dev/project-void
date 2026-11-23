#!/usr/bin/env python

from delores_paths import document
from inference_utils import *

context_window_size: int = 128_000
classify_instructions_path = document("statement_type_classifier.instructions")


#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################
# 1. Define a dummy callback function
def silent_log_callback(level, message, user_data): pass


# 2. Convert it to a C-compatible function pointer
log_callback = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)(silent_log_callback)
# 3. Register the callback to replace the standard logger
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
        """
        Initializes the native llama.cpp engine.
        Hardware-optimized for your ThinkPad P70 (Skylake AVX2 + 64GB RAM).
        """
        # Hardcode the core performance flags into the parent constructor to guarantee speed
        kwargs["n_ctx"] = kwargs.get("n_ctx", 4096)  # Set a realistic context size for rapid testing
        kwargs["n_threads"] = 4  # Sweet spot for your 8-core CPU to prevent memory cache bottlenecks
        kwargs["n_batch"] = 512  # Blasts through prompt processing chunks using fast AVX2 vectors

        print(f"[*] Instantiating native llama.cpp execution graph on CPU...")
        super().__init__(model_path=model_path, *args, **kwargs)
        print("[+] Native AVX2 llama_cpp engine loaded successfully.")

    def shutdown(self):
        """Programmatic cleanup to free resources and explicitly close the session context"""
        try:
            self.close()  # Hard-baked clean closing to prevent runtime exceptions
            print("[+] Native llama_cpp session instance closed successfully.")
        except Exception as e:
            print(f"[-] Warning during model shutdown cleanup: {e}")

    def emo_inference(self, messages, temperature: float = 0.25):
        i = time.time()
        response = self.create_chat_completion(
            messages=messages,
            temperature=temperature,
            min_p=0.05,
            top_p=0.5,
            top_k=20,
            stop=["\n", "User:"]
        )
        try:
            if len(messages) == 1:
                print(messages[0]["content"])
            else:
                print(messages[1]["content"])
        except:
            pass

        printTotalRuntime(i)
        response_content = response["choices"][0]["message"]["content"].strip()
        return json.loads(response_content)

    def inference(self, messages, max_tokens: int = 100, temperature: float = 0.25) -> str:
        i = time.time()
        response = self.create_chat_completion(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            min_p=0.05,
            top_p=0.5,
            top_k=20,
            stop=["\n", "User:"]
        )
        try:
            if len(messages) == 1:
                print(messages[0]["content"])
            else:
                print(messages[1]["content"])
        except:
            pass

        printTotalRuntime(i)
        return response["choices"][0]["message"]["content"].strip()

    def text_inference(self, text: str, max_tokens: int = 100, temperature: float = 0.25):
        response = self.create_completion(
            prompt=text,
            max_tokens=max_tokens,
            temperature=temperature
        )
        return response["choices"][0]["text"].strip()

    def classify_statement(self, statement: str):
        response = self.create_completion(
            prompt=model_server.statement_classifier_instructions(statement),
            max_tokens=4,
            temperature=0.0,
            echo=False
        )
        return response["choices"][0]["text"].strip()
