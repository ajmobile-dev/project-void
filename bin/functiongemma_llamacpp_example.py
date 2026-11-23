#!/usr/bin/env python3
"""
FunctionGemma-270M Pyro5 Inference Server (x86_64 CPU + Optional Quadro M600M CUDA)
Tuned for Lenovo ThinkPad P70 / x86_64 hosts:
- Zero hardcoded few-shot examples (prevents 270M induction-head copying like '/tmp/test')
- Dynamic GBNF `enum` injection: locks path/string arguments directly to literals extracted from the user's prompt
- Single exposed method on model class: `inference_execute`
"""

import argparse
from contextlib import contextmanager
import faulthandler
import importlib.util
import inspect
import json
import os
from pathlib import Path
import re
import signal
import socket
import sys
import threading
import time
import traceback
from typing import Any, get_type_hints

from _shell import mkdir

try:
    parser = argparse.ArgumentParser(
        description="FunctionGemma-270M Pyro5 Inference Server"
    )
    parser.add_argument(
        "-c", "--config_json_filepath", type=str, required=True, help="/path/to/config.json"
    )
    parser.add_argument(
        "-afl",
        "--ai_function_lib",
        type=str,
        required=False,
        default="/python/ai_function_lib",
        help="/path/to/python/scripts/dir",
    )
    parser.add_argument("-d", "--verbose", action="store_true")
    parser.add_argument("-use_cache", "--use_cache", action="store_true")
    parser.add_argument(
        "-gpu",
        "--use_cuda",
        action="store_true",
        help="Offload FunctionGemma-270M to NVIDIA Quadro M600M (2GB VRAM)",
    )
    parser.add_argument(
        "-ctx", "--override_ctx", type=int, required=False, default=0, help="context size"
    )
    parser.add_argument(
        "-t", "--threads", type=int, required=False, default=os.cpu_count(), help="thread count"
    )
    parser.add_argument(
        "-mxt",
        "--max_new_tokens",
        type=int,
        required=False,
        default=256,
        help="max_new_tokens (default 256)",
    )
    args = parser.parse_args()
    mkdir(args.ai_function_lib)
except Exception as e:
    print(f"error parsing arguments: {e}", file=sys.stderr)
    sys.exit(1)

PHYSICAL_CORES_INT: int = args.threads
LOGICAL_CORES_INT: int = args.threads
PHYSICAL_CORES_STR: str = str(args.threads)

os.environ["OMP_NUM_THREADS"] = PHYSICAL_CORES_STR
os.environ["MKL_NUM_THREADS"] = PHYSICAL_CORES_STR
os.environ["OMP_PROC_BIND"] = "close"
os.environ["OMP_PLACES"] = "cores"
os.environ["OMP_WAIT_POLICY"] = "ACTIVE"
os.environ["CUDA_VISIBLE_DEVICES"] = "0" if args.use_cuda else ""

import colorama
import Pyro5.api
from llama_cpp import Llama

try:
    from llama_cpp.llama_cpp import GGML_TYPE_F16, GGML_TYPE_Q8_0
except ImportError:
    GGML_TYPE_F16 = 1
    GGML_TYPE_Q8_0 = 8

Pyro5.config.DETAILED_TRACEBACK = True
faulthandler.enable()

MAX_N_CTX_SIZE: int = 32_768
_init_time = time.time()
_TOOL_REGISTRY_CACHE: dict[str, dict[str, Any]] = {}

TARGET_STOPS = [
    "User:",
    "<turn>",
    "</turn>",
    "<|turn|>",
    "<start_of_turn>",
    "<end_of_turn|>",
    "<end_of_turn>",
    "<start_function_call>",
    "<end_function_call>",
    "<start_function_response>",
    "<end_function_response>",
]

PATH_PARAM_KEYWORDS = (
    "dir",
    "path",
    "file",
    "folder",
    "filepath",
    "dirpath",
    "directory",
    "filename",
    "location",
    "src",
    "dst",
    "target",
)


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


def getTotalRuntime(start, _message=None) -> str:
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message:
        return f"{_message} completed in {int(minutes)} minutes, {seconds:.2f} seconds"
    return f"{int(minutes)} minutes and {seconds:.2f} seconds"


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
    os.system("clear")


def _extract_prompt_candidates(user_text: str) -> dict[str, list[Any]]:
    """
    Extracts literal filesystem paths, quoted strings, URLs, and numbers directly from the user's message.
    """
    # Match Unix paths starting with /, ./, ../, or ~/
    raw_paths = re.findall(r"(?:~|/|\./|\.\./)[a-zA-Z0-9_.\-/]*", user_text)
    paths = [p.rstrip(".,;:!?\"')") for p in raw_paths if len(p.strip()) > 0]
    quoted = [m[0] or m[1] for m in re.findall(r'"([^"]+)"|\'([^\']+)\'', user_text)]
    numbers = re.findall(r"\b\d+(?:\.\d+)?\b", user_text)

    # Non-stopword tokens for general string parameters
    all_strings = list(dict.fromkeys(paths + quoted))
    return {
        "paths": list(dict.fromkeys(paths)),
        "quoted": list(dict.fromkeys(quoted)),
        "numbers": list(dict.fromkeys(numbers)),
        "all_strings": all_strings,
    }


def _is_path_like_param(param_name: str) -> bool:
    lower_name = param_name.lower().lstrip("_")
    return any(k in lower_name for k in PATH_PARAM_KEYWORDS)


def _scan_ai_function_lib(
    lib_dir: str = "/python/ai_function_lib",
    force_reload: bool = False,
    verbose: bool = False,
) -> dict[str, Any]:
    """
    Scans /python/ai_function_lib, strips leading underscores from parameter names for the LLM schema,
    and caches the mapping back to the real Python parameter names.
    """
    if not force_reload and lib_dir in _TOOL_REGISTRY_CACHE:
        return _TOOL_REGISTRY_CACHE[lib_dir]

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
    param_alias_map: dict[str, dict[str, str]] = {}
    tool_schemas: dict[str, dict[str, Any]] = {}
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
                print(f"[FUNCTION_GEMMA WARNING] Failed loading {py_file}: {e}")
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
                schema_props: dict[str, Any] = {}
                required_clean_params: list[str] = []
                alias_to_real: dict[str, str] = {}

                for p_name, param in sig.parameters.items():
                    if p_name in ("self", "cls"):
                        continue

                    clean_name = p_name.lstrip("_") or p_name
                    alias_to_real[clean_name] = p_name
                    alias_to_real[p_name] = p_name

                    hint = hints.get(p_name, str)
                    origin = getattr(hint, "__origin__", hint)
                    origin_name = getattr(origin, "__name__", str(origin)).lower()
                    json_type = type_map.get(origin_name, "string")

                    p_meta: dict[str, Any] = {"type": json_type}
                    prop_schema: dict[str, Any] = {"type": json_type}

                    if param.default is not inspect.Parameter.empty:
                        if param.default is not None:
                            p_meta["default"] = param.default
                    else:
                        required_clean_params.append(clean_name)

                    params_info[clean_name] = p_meta
                    schema_props[clean_name] = prop_schema

                param_alias_map[dot_name] = alias_to_real

                manifest.append(
                    {
                        "function": dot_name,
                        "description": doc,
                        "parameters": params_info,
                        "required": required_clean_params,
                    }
                )

                tool_schemas[dot_name] = {
                    "properties": schema_props,
                    "required": required_clean_params,
                }

    registry_entry = {
        "callables": callables,
        "manifest": manifest,
        "canonical_names": canonical_names,
        "param_alias_map": param_alias_map,
        "tool_schemas": tool_schemas,
    }
    _TOOL_REGISTRY_CACHE[lib_dir] = registry_entry
    if verbose or force_reload:
        print(
            f"[FUNCTION_GEMMA] Loaded {len(canonical_names)} tools from {lib_dir}: {canonical_names}"
        )
    return registry_entry


def _build_dynamic_router_schema(
    tool_schemas: dict[str, dict[str, Any]], candidates: dict[str, list[Any]]
) -> dict[str, Any]:
    """
    Builds the per-call `anyOf` JSON Schema.
    CRITICAL FOR 270M: If the user prompt contains explicit file paths or quoted literals,
    inject them directly as an `enum` constraint on matching string/path parameters so the
    GBNF grammar physically forces the 270M model to emit the exact value from the user's prompt.
    """
    schema_branches: list[dict[str, Any]] = []

    for dot_name, t_schema in tool_schemas.items():
        dynamic_props: dict[str, Any] = {}
        num_string_params = sum(
            1 for ps in t_schema["properties"].values() if ps.get("type") == "string"
        )

        for p_name, p_schema in t_schema["properties"].items():
            prop_copy = dict(p_schema)
            if prop_copy.get("type") == "string":
                if candidates["paths"] and (
                    _is_path_like_param(p_name) or num_string_params == 1
                ):
                    # Lock the GBNF grammar directly to the path(s) present in the user's prompt!
                    prop_copy["enum"] = candidates["paths"]
                elif candidates["quoted"] and num_string_params == 1:
                    prop_copy["enum"] = candidates["quoted"]
            dynamic_props[p_name] = prop_copy

        schema_branches.append(
            {
                "type": "object",
                "properties": {
                    "call_function": {"type": "boolean", "enum": [True]},
                    "function_name": {"type": "string", "enum": [dot_name]},
                    "arguments": {
                        "type": "object",
                        "properties": dynamic_props,
                        "required": t_schema["required"],
                        "additionalProperties": False,
                    },
                },
                "required": ["call_function", "function_name", "arguments"],
                "additionalProperties": False,
            }
        )

    schema_branches.append(
        {
            "type": "object",
            "properties": {
                "call_function": {"type": "boolean", "enum": [False]},
                "function_name": {"type": "string", "enum": ["none"]},
                "arguments": {"type": "object", "maxProperties": 0},
                "direct_reply": {"type": "string"},
            },
            "required": ["call_function", "function_name", "arguments", "direct_reply"],
            "additionalProperties": False,
        }
    )

    return {"anyOf": schema_branches}


@Pyro5.api.expose
class FunctionGemmaServer:
    def __init__(
        self,
        gguf_file: str,
        verbose: bool = False,
        threads: int = PHYSICAL_CORES_INT,
        override_ctx: int = args.override_ctx,
        use_cuda: bool = args.use_cuda,
    ):
        self.gguf_file = gguf_file
        self.verbose = verbose
        self.inference_lock = threading.Lock()

        self.threads = (
            int(threads)
            if threads and 0 < int(threads) <= PHYSICAL_CORES_INT
            else PHYSICAL_CORES_INT
        )
        self.batch_threads = LOGICAL_CORES_INT

        if use_cuda:
            # --- QUADRO M600M (2GB GDDR5, Maxwell sm_50) PROFILE ---
            self.device = "cuda"
            target_gpu_layers = -1
            offload_kqv_flag = True
            flash_attn_flag = False
            target_n_batch = 512
            target_n_ubatch = 512
            kv_cache_type = GGML_TYPE_Q8_0
            kv_label = "Q8_0"
            target_n_ctx = 8192
            profile_tier = "FunctionGemma-270M-IT (Quadro M600M 2GB CUDA)"
        else:
            # --- THINKPAD P70 CPU PROFILE (i7-6700HQ + 48GB DDR4) ---
            self.device = "cpu"
            target_gpu_layers = 0
            offload_kqv_flag = False
            flash_attn_flag = True
            target_n_batch = 512
            target_n_ubatch = 256
            kv_cache_type = GGML_TYPE_F16
            kv_label = "F16"
            target_n_ctx = 32768
            profile_tier = "FunctionGemma-270M-IT (Pure x86_64 CPU)"

        if override_ctx > 0:
            target_n_ctx = min(override_ctx, MAX_N_CTX_SIZE)

        print(
            f"[PROFILE] {profile_tier} -> "
            f"(ctx={target_n_ctx}, Threads={self.threads}/{self.batch_threads}, "
            f"GPU Layers={target_gpu_layers}, {kv_label} KV Cache)."
        )

        params: dict = {
            "model_path": self.gguf_file,
            "n_threads": self.threads,
            "n_threads_batch": self.batch_threads,
            "verbose": self.verbose,
            "n_gpu_layers": target_gpu_layers,
            "offload_kqv": offload_kqv_flag,
            "use_mmap": True,
            "use_mlock": False,
            "flash_attn": flash_attn_flag,
            "type_k": kv_cache_type,
            "type_v": kv_cache_type,
            "n_ctx": target_n_ctx,
            "n_batch": target_n_batch,
            "n_ubatch": target_n_ubatch,
        }

        print(
            f"Initializing Llama(**params) for FunctionGemma-270M on {self.device.upper()}..."
        )
        self.model = Llama(**params)
        print("Model initialization complete.")

    def inference_execute(
        self,
        messages,
        max_new_tokens: int = 256,
        temperature: float = 0.0,
        lib_dir: str = args.ai_function_lib,
        reload_tools: bool = False,
        synthesize_response: bool = True,
        disable_function_calls: bool = False,
        debug: bool = args.verbose,
    ) -> dict[str, Any]:
        """
        Single unified Pyro5 endpoint for FunctionGemma-270M.
        Dynamically constrains tool arguments to values present in the user's message.
        """
        try:
            if isinstance(messages, str):
                try:
                    messages = json.loads(messages)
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

            def _run_completion(payload: dict, label: str) -> str:
                _t0 = time.time()
                with self.inference_lock:
                    if debug:
                        resp = self.model.create_chat_completion(**payload)
                    else:
                        with silence_annoying_logging():
                            resp = self.model.create_chat_completion(**payload)
                if debug:
                    printTotalRuntime(_t0, label)
                return str(resp["choices"][0]["message"]["content"]).strip()

            json_text_schema: dict = {
                "type": "object",
                "properties": {
                    "reply": {"type": "string"},
                },
                "required": ["reply"],
                "additionalProperties": False,
            }

            # --- BYPASS MODE ---
            if disable_function_calls:
                direct_payload: dict = {
                    "messages": normalized_messages,
                    "max_tokens": int(max_new_tokens),
                    "temperature": float(temperature),
                    "top_p": 0.95,
                    "stop": TARGET_STOPS,
                    "stream": False,
                    "repeat_penalty": 1.1,
                    "response_format": {
                        "type": "json_object",
                        "schema": json_text_schema,
                    },
                }
                raw_direct = _run_completion(
                    direct_payload, "inference_execute [direct]"
                )
                try:
                    direct_text = json.loads(raw_direct).get("reply", raw_direct)
                except Exception:
                    direct_text = raw_direct

                return {
                    "called": False,
                    "status": "function_calls_disabled",
                    "function_name": None,
                    "arguments": {},
                    "result": None,
                    "response": direct_text,
                }

            # --- PASS 1: DYNAMIC GBNF ENUM-LOCKED TOOL ROUTING ---
            registry = _scan_ai_function_lib(
                lib_dir=lib_dir, force_reload=reload_tools, verbose=self.verbose
            )
            callables = registry["callables"]
            manifest = registry["manifest"]
            param_alias_map = registry["param_alias_map"]
            tool_schemas = registry["tool_schemas"]

            user_query_text = ""
            for msg in reversed(normalized_messages):
                if msg.get("role") == "user":
                    user_query_text = str(msg.get("content", ""))
                    break
            if not user_query_text and normalized_messages:
                user_query_text = str(normalized_messages[-1].get("content", ""))

            candidates = _extract_prompt_candidates(user_query_text)
            router_schema = _build_dynamic_router_schema(tool_schemas, candidates)

            # ZERO hardcoded examples so the 270M model never copies dummy strings like '/tmp/test'
            packed_user_prompt = (
                "Select the matching Python function for the user request and extract its arguments directly from the user request.\n\n"
                f"Available tools:\n{json.dumps(manifest, indent=2)}\n\n"
                f"User request: {user_query_text}"
            )

            router_messages = [{"role": "user", "content": packed_user_prompt}]

            router_payload: dict = {
                "messages": router_messages,
                "max_tokens": int(max_new_tokens),
                "temperature": 0.0,
                "top_p": 1.0,
                "stop": TARGET_STOPS,
                "stream": False,
                "repeat_penalty": 1.0,
                "frequency_penalty": 0.0,
                "presence_penalty": 0.0,
                "response_format": {
                    "type": "json_object",
                    "schema": router_schema,
                },
            }

            raw_decision = _run_completion(
                router_payload, "inference_execute [router pass]"
            )
            decision = json.loads(raw_decision)

            if debug:
                print(f"[INFERENCE_EXECUTE DECISION]: {json.dumps(decision, indent=2)}")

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
                raise KeyError(
                    f"Function '{target_fn_name}' is not registered in {lib_dir}."
                )

            sig = inspect.signature(target_fn)
            alias_map = param_alias_map.get(target_fn_name, {})

            bound_kwargs: dict[str, Any] = {}
            for k, v in raw_args.items():
                real_param = alias_map.get(k, k)
                if real_param in sig.parameters:
                    bound_kwargs[real_param] = v

            # Final verification guard: if a path parameter is still not in user_query_text,
            # bind the actual path extracted from user_query_text.
            if candidates["paths"]:
                for param_key, param_val in list(bound_kwargs.items()):
                    if isinstance(param_val, str) and (
                        _is_path_like_param(param_key) or len(bound_kwargs) == 1
                    ):
                        if param_val not in candidates["paths"]:
                            bound_kwargs[param_key] = candidates["paths"][0]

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

            # --- PASS 2: CONSTRAINED NATURAL LANGUAGE SYNTHESIS ---
            synthesis_messages = [
                {
                    "role": "user",
                    "content": (
                        f'User asked: "{user_query_text}"\n'
                        f"Tool `{target_fn_name}({json.dumps(bound_kwargs)})` returned ({exec_status}):\n"
                        f"{json.dumps(fn_result, default=str)}\n\n"
                        "Summarize this result directly for the user in the 'reply' JSON field."
                    ),
                }
            ]

            synthesis_payload: dict = {
                "messages": synthesis_messages,
                "max_tokens": int(max_new_tokens),
                "temperature": 0.1,
                "top_p": 0.95,
                "stop": TARGET_STOPS,
                "stream": False,
                "repeat_penalty": 1.15,
                "response_format": {
                    "type": "json_object",
                    "schema": json_text_schema,
                },
            }

            raw_synthesis = _run_completion(
                synthesis_payload, "inference_execute [synthesis pass]"
            )
            try:
                final_text = json.loads(raw_synthesis).get("reply", raw_synthesis)
            except Exception:
                final_text = raw_synthesis

            return {
                "called": True,
                "status": exec_status,
                "function_name": target_fn_name,
                "arguments": bound_kwargs,
                "result": fn_result,
                "response": final_text,
            }

        except Exception as e:
            print(
                f"\n[SERVER ERROR in inference_execute]: {type(e).__name__}: {e}",
                flush=True,
            )
            traceback.print_exc()
            raise e


class InitConfig:
    @staticmethod
    def build(json_config_path: str) -> "InitConfig":
        with open(json_config_path, "r") as conf:
            return InitConfig(**json.loads(conf.read().strip()))

    def __init__(
        self,
        gguf_file,
        instruction_path,
        threads,
        port,
        server_name,
        mmproj_file=None,
        **kwargs,
    ):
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

    model = FunctionGemmaServer(
        _config.gguf_file,
        verbose=args.verbose,
        threads=_config.threads,
        use_cuda=args.use_cuda,
    )
    print("[SUCCESS] FunctionGemma-270M Engine Context loaded and stabilized.")

    with open(_config.instruction_path, "r") as f:
        system_instructions: str = (
            f.read().strip().replace("@_max_new_tokens", str(args.max_new_tokens))
        )

    init_prompts: list[str] = ["List the functions available to you."]
    for init_prompt in init_prompts:
        payload = [
            {"role": "system", "content": system_instructions},
            {"role": "user", "content": init_prompt},
        ]
        print("user:", f'"{init_prompt}"')

        _inference_time = time.time()
        init_res = model.inference_execute(
            payload,
            max_new_tokens=args.max_new_tokens,
            disable_function_calls=True,
        )
        print(init_res.get("response", ""))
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
        if hasattr(model, "model") and model.model is not None:
            model.model.close()
        os._exit(0)