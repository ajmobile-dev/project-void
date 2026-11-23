#!/usr/bin/env python
from delores_paths import document
import sys

from inference_utils import llm_session_payload_message, llm_session_payload


MAX_N_CTX_SIZE:int = 128_000
from _shell import *


from openai.types.chat import (
    ChatCompletionSystemMessageParam,ChatCompletionUserMessageParam, ChatCompletionAssistantMessageParam, ChatCompletionToolMessageParam
)


_init_time = time.time()



@Pyro5.api.expose
class IntelOptimizedModel:

    def __init__(self, gguf_path: str, use_amx: bool, use_idp: bool, n_ctx:int):
        IntelOptimizedModel.check_intel_environment()
        self.gguf_path = gguf_path

        # 1 . Environment Tuning
        if use_idp:
            # Enforce strict single-threaded boundaries across standard MKL/OMP frameworks
            os.environ["OMP_NUM_THREADS"] = "1"
            os.environ["MKL_NUM_THREADS"] = "1"
            os.environ["OPENBLAS_NUM_THREADS"] = "1"
            os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
            os.environ["NUMEXPR_NUM_THREADS"] = "1"

        if use_amx:
            os.environ["ONEDNN_MAX_CPU_ISA"] = "AVX512_CORE_AMX"
            #print("[CONFIG] Intel AMX ISA prioritization flag asserted in runtime environment variables.")
        else:
            os.environ["ONEDNN_MAX_CPU_ISA"] = "AVX2"
        try:
            from llama_cpp import Llama
        except ImportError:
            #print("[CRITICAL] Dependency 'llama-cpp-python' missing.")
            #print("Please ensure it is installed in your IDP environment via: pip install llama-cpp-python")
            sys.exit(1)

        start_load = time.perf_counter()

        # Load model with dedicated context caching capacity to preserve structural tokens across loops
        self.model = Llama(
            model_path=gguf_path,
            n_ctx=n_ctx,  # Total context window allocation
            n_threads=6,  # Constrain background execution strictly to a single execution thread
            n_batch=6,  # Synchronous token evaluation pattern
            verbose=False,  # Keep stdout clean of backend telemetry dump logs
            embedding=False,  # Disable unused tensor overhead allocations
            cache_capacity=1024 * 1024 * 1024  # Allocate a 256MB internal KV cache arena in RAM
        )
        load_duration = time.perf_counter() - start_load
        #print(f"[MODEL] Loaded from disk in {load_duration:.2f} seconds.")
        # 5. Mandatory KV Cache Warmup & Memory Priming
        #print("[WARMUP] Initializing internal KV Cache structures and forcing physical memory page-in...")
        warmup_start = time.perf_counter()
        warmup_prompt = "<bos><start_of_turn>user\nInitialize context registry matrix.<end_of_turn>\n<start_of_turn>model\n"
        # Execute a silent single-token run to stabilize DDR4 memory bus pipelines before evaluation
        _ = self.model(
            warmup_prompt,
            max_tokens=1,
            temperature=0.0,
            stop=["<end_of_turn>", "<eos>"]
        )
        warmup_duration = time.perf_counter() - warmup_start
        #print(f"[WARMUP] Memory structures primed and stabilized in {warmup_duration:.2f} seconds.")




    @staticmethod
    def check_intel_environment() -> None:
        #print("[INIT] Checking execution environment...")
        try:
            import numpy as np
            if hasattr(np.__config__, 'get_info'):
                config_str = str(np.__config__.get_info("backend_info")) + str(np.__config__.get_info("mkl"))
            else:
                config_str = str(np.__config__.__dict__)
            if "mkl" in config_str.lower() or "intel" in config_str.lower():
                pass
                #print("[INFO] Intel Distribution for Python (IDP) / MKL optimization detected.")
            else:
                pass
                #print("[WARNING] Running on standard open-source NumPy wrapper.")
                #print("          Backend Engine: OpenBLAS detected via system discovery logs.")
        except Exception as e:
            pass
            #print(f"[WARNING] Diagnostics bypassed. Native configuration exception: {e}")

    @staticmethod
    def toChatCompletionMessage(user_input: str, instructions:str) -> list[dict]:
            return [
                {"role": "system", "content": instructions }
                , {"role": "user", "content":user_input}
            ]



    def query_model(self, messages, max_tokens:int, temperature:float= 0.085, top_p:float = 0.9, stream:bool=False):
        return self.model.create_chat_completion(
            messages = messages,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            stop=["User:"],  # Standard baseline safety stop token boundary
            stream=stream
        )

    def inference(self, messages, max_new_tokens:int):
        response =  self.query_model(messages, max_new_tokens)
        return response["choices"][0]["message"]["content"].strip()

    def stream(self, messages, max_tokens:int):
        return self.query_model(messages, max_tokens, True)



if __name__ == "__main__":

    instruction_xml_path:str=document("system-instructions.xml")
    from _shell import *

    try: __gguf_file:str=sys.argv[1]
    except Exception as e:
        print(in_red(str(e)))
        sys.exit(1)

    __ai_name:str="vicki"
    __stream:bool=False
    __port:int=4080
    __max_new_tokens = 250
    __use_amx = True
    __use_idp = True

    model: IntelOptimizedModel = IntelOptimizedModel(gguf_path=__gguf_file, use_amx=__use_amx, use_idp=__use_idp, n_ctx=MAX_N_CTX_SIZE)

    #-n vivica -d --use_amx --use_idp -n_ctx 1.0 -mt 8 -t 0.0 -g /python/core_models/gguf/gemma-4-e4b-it-qat-q4_0-gguf/gemma-4-E4B_q4_0-it.gguf'

    system_instructions:str  = open(instruction_xml_path, "r").read().strip()
    system_instructions: str = system_instructions.replace("@_max_new_tokens", str(__max_new_tokens))
    system_instructions: str = system_instructions.replace("@_ai_name", __ai_name)

    #print(f"inferencing: {__gguf_file}")

    print(__gguf_file+"\n__________________________________________________________________________________________________________")

    payload: llm_session_payload = llm_session_payload()
    for instruction in open(document("core_instructions.txt")).read().splitlines():
        payload.add_core_instruction(instruction)
    payload.add_core_instruction(f"Your name is {__ai_name}.")

    for user_input in list(map(lambda s: re.sub(r"\.+$",".",s.replace("@_name",__ai_name))  .strip() ,open(document("disfluent_statements.txt"),"r").readlines())):
        messages = IntelOptimizedModel.toChatCompletionMessage(user_input=user_input, instructions=system_instructions)
        start = time.time()

        response = (
            model.inference(messages, max_new_tokens=__max_new_tokens)
            if not __stream
            else model.stream(messages, __max_new_tokens)
        )

        if "_acknowledge_direct" in response:
            response = in_ltgreen(response)

        elif "_acknowledge_mentioned" in response:
            response = in_yellow(response)

        else: response = in_red(response)
#
        rt:tuple[int,int] = getruntime_min_sec(start)
        rt_message:str = f"{int(rt[0])}m, {int(rt[1])}s"
        #rt_message:str = in_green(rt_message) if rt[1] < 2 else rt_message

        user_input = user_input.lower().replace(__ai_name.lower(), in_ltgreen(__ai_name.lower()))
        print( rt_message, response , user_input)


        #print(model.inference(llm_session_payload_message(user_input, payload), max_new_tokens=max_new_tokens))

        if not __stream:
            print( getTotalRuntime(start) ,response, user_input)
        else:
            for word in response:
                print(word, end="", flush=True)
            print()




    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=__port)
    uri = str(daemon.register(obj_or_class=model, objectId=__ai_name)).lower()
    print(f"kill -9 {os.getpid()}")
    printTotalRuntime(_init_time, uri.replace("0.0.0.0", "hostname"))

    daemon.requestLoop()

    model.close()
    del model

    gc.collect()
