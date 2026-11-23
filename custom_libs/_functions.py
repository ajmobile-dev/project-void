import json
import os
import pyarrow
import sys
import argparse
import logging
import warnings
import signal

os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
import psutil
with (warnings.catch_warnings()):
    warnings.simplefilter("ignore")
    import torch
    torch._logging.set_logs(all=logging.ERROR)
    torch.backends.cuda.enable_mem_efficient_sdp(False)
    torch.backends.cuda.enable_flash_sdp(False)
    from transformers.utils.logging import (disable_progress_bar, enable_progress_bar, set_verbosity_warning, set_verbosity_debug, set_verbosity_error, set_verbosity_info)
    disable_progress_bar()
    set_verbosity_error()
    from transformers import BatchEncoding, AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, StoppingCriteria, StoppingCriteriaList

def setVerbosity(on:bool):
    if on:
        set_verbosity_info()
    else:
        set_verbosity_error()

def debugOn(): set_verbosity_debug()
def debugOff(): set_verbosity_info()

from itertools import islice
from functools import partial
def handle_exit(sig, frame):
    print(f"signal {sig} received.")
    print(f"terminating {sig}")
    os._exit(0)

signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
signal.signal(signal.SIGQUIT, handle_exit)
#signal.signal(signal.SIGSTOP, handle_exit)
import boto3
import html
from bs4 import BeautifulSoup
from PIL import Image

import re
import shutil
import threading
import time
from pathlib import Path
import pyarrow.parquet as parquet
from datasets import Dataset, load_from_disk, load_dataset, concatenate_datasets
from datasets import IterableDataset, load_dataset, IterableColumn
import pathlib
import pyarrow.compute as pc
import numpy as np
import torch
import gc
import io
import requests
import datasets
import pandas as pd
from datasets import IterableColumn, IterableDataset
from datasets.formatting.formatting import LazyBatch
from datasets import IterableDataset, Features, Value
import multiprocess
from datasets.utils import disable_progress_bar
#multiprocess.set_start_method("spawn")
#multiprocess.set_start_method("spawn", force=True)
from pympler import asizeof



import resource


def set_memory_max(gigabytes:float):
    # Convert GB to bytes
    bytes_limit = int(gigabytes * 1024 * 1024 * 1024)
    # Retrieve the system hard limit
    _, hard = resource.getrlimit(resource.RLIMIT_AS)
    # Apply the new limit
    resource.setrlimit(resource.RLIMIT_AS, (bytes_limit, hard))

is_cuda = torch.cuda.is_available()
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
_use_cpu = not torch.cuda.is_available()
torch.backends.cpu.enabled = not torch.cuda.is_available()
_fp16 = True if torch.cuda.is_available() else False
_bf16 = False if torch.cuda.is_available() else True


functions_start_time=time.time()


#,"books_dataset" : load_dataset("lucadiliello/bookcorpusopen", split="train",  streaming=False)
# ,"wikipedia_dataset" : load_dataset(path="text", data_dir="/python/datasets/wikipedia/", split="train", streaming=False)
# ,"openbmb" : load_dataset( "openbmb/UltraChat", name="default", split="train", streaming=False)
# ,"text_dataset": load_dataset("text", data_dir="/python/text/", split="train", streaming=False)




class TokenCounter:
    def __init__(self):
        self.total = 0
        self._lock = threading.Lock()

    def add(self,count:int)->int:
        with self._lock:
            self.total += count

    def getTotal(self,formatted:bool=False):
        return format_large_number(self.total) if formatted else self.total





def _memory_object(): return psutil.virtual_memory()


def _avalable_memory()->float: return (_memory_object().available / (1024 ** 3))
def _avalable_memory_str() -> str : return format_size(_avalable_memory())
def _used_memory_percentage()->float: return _memory_object().percent
def _used_memory_percentage_str(): return f"{_used_memory_percentage()}%"

def _not_private(string:str)->bool:
    is_regular_ =  re.search("_$",string) is None and re.search("^_",string) is None
    return is_regular_

def _is_callable(obj, name:str)->bool:
    return callable(getattr(obj, name))

def _not_callable(obj, name:str)->bool: return not _is_callable(obj, name)


def size_of(obj)->int: return asizeof.asizeof(obj)
def size_of_str(obj)->str: return format_size(size_of(obj))


def for_input_ids_token_count(obj:BatchEncoding): return [len(ids) for ids in obj["input_ids"]]

def getParameterCount(_model)->int: return _model.num_parameters()
def getParameterCounts(_model): return _model.num_parameters(), format_large_number(_model.num_parameters())
def printParameterCount(_model): print(f"model parameter count::: {_model.num_parameters()} ~ {format_large_number(_model.num_parameters())}")


def download_cleaned_text_file(url, save_as):
    lines:list[str] = requests.get(url).content.decode('utf-8').splitlines()
    lines: list[str] = list(map(lambda line: line.strip() , filter(lambda line: len(line.strip()) > 0  and line.isascii()  , lines)))
    rm(save_as)
    if not Path(save_as).parent.exists(): mkdir(str(Path(save_as).parent.resolve()))
    for line in lines: print(line, file=open(save_as, "a"))

def save_as(url, filename):
    response = requests.get(url)
    if response.status_code == 200:
        # Open a local file in 'write binary' (wb) mode
        with open(filename, "wb") as file:
            file.write(response.content)
        print(f"{filename} saved.")
    else:
        print(f"Failed to download. Status code: {response.status_code}")

# Define the generator for batch tokenization
def tokenize_generator(batch, tokenizer, max_length=128):
    # Process the text column as a list of strings
    tokenized_batch = tokenizer(batch["text"] , truncation=True, padding="max_length", max_length=512, return_token_type_ids=False)
    # The tokenizer yields the mapped output (input_ids, attention_mask)
    for i in range(len(batch["text"])):
        yield {
            "input_ids": tokenized_batch["input_ids"][i],
            "attention_mask": tokenized_batch["attention_mask"][i]
        }


# 4. Concatenate and chunk sequences
def pack_sequences(batch, tokenizer, context_length:int):
    # Concatenate all tokenized texts with EOS tokens
    concatenated_tokens = {"input_ids": []}
    for ids in batch["input_ids"]:
        concatenated_tokens["input_ids"].extend(ids + [tokenizer.eos_token_id])

    # Split the concatenated sequence into chunks of `context_length`
    total_length = len(concatenated_tokens["input_ids"])
    total_length = int((total_length // context_length) * context_length)

    result = {
        "input_ids": [
            concatenated_tokens["input_ids"][i: i + context_length]
            for i in range(0, total_length, context_length)
        ]
    }

    # For causal LMs, labels are the same as input_ids
    result["labels"] = result["input_ids"].copy()
    return result


def readFile(filepath:str)->str: return open(filepath,"r").read().strip()

def readNlines(filepath:str, limit:int=1)->list[str]:
    return list(islice(open(filepath,"r"),limit))

def readLines(filepath:str)->list[str]:
    return open(filepath,"r").read().splitlines()

def count_tokenized_dataset_tokens(dataset:Dataset)->int:
    dataset_input_ids: datasets.arrow_dataset.Column = dataset["input_ids"]
    token_count:int=0
    for input_ids in dataset_input_ids: token_count += sum(input_ids)
    return token_count


def count_dataset_tokens(dataset:Dataset, tokenizer)->int:
    dataset_texts: datasets.arrow_dataset.Column = dataset["text"]
    token_count:int=0
    for text in dataset_texts:
        input_ids = tokenizer(text, truncation=True, padding="max_length", max_length=512, return_token_type_ids=False)["input_ids"]
        token_count += sum([len(input_id) for input_id in input_ids])
    return token_count

def mark_token_count_goal(data):
    global total_tokens, _target_token_count, map_marker, target_count_marked, target_dataset_token_count_marker, target_dataset_token_count_actual
    #if total_tokens < _target_token_count:
    total_tokens += sum(data["token_count"])
    if not target_count_marked and total_tokens > _target_token_count:
        target_count_marked = True
        target_dataset_token_count_actual = total_tokens
        target_dataset_token_count_marker = map_marker
    map_marker+=1

    #return data
#


def clear_console(): os.system('cls' if os.name == 'nt' else 'clear')

def getParentDirectory(path:str)->str: return str(getParentDirectoryPath(path).resolve())

def getParentDirectoryPath(path:str)->Path: return Path(path).parent

def load_local_dataset(directory:str)->Dataset:
    return load_from_disk(directory)

def format_large_number(num):
    if abs(num) >= 1_000_000_000: return f"{num / 1_000_000_000:.1f}B"
    elif abs(num) >= 1_000_000: return f"{num / 1_000_000:.1f}M"
    elif abs(num) >= 1_000: return f"{num / 1_000:.1f}K"
    return str(num)


def add_labels(data):
    data["labels"] = data["input_ids"]
    return data


def count_tokens(batch, _tokenizer):
    encodings = _tokenizer(batch["text"], add_special_tokens=True)
    return {"token_count": [len(ids) for ids in encodings["input_ids"]]}

def countTokens(text:str, tokenizer)->int:
    encodings = tokenizer(text, add_special_tokens=True, truncation=True, padding="max_length", max_length=512, return_token_type_ids=False)
    return sum([len(input_ids) for input_ids in encodings["input_ids"]])


def tokenize_v1(data,_tokenizer):
    #return_tensors="pt"
    encoded = _tokenizer(data["text"] , truncation=True, padding="max_length", max_length=512, return_token_type_ids=False)
    #encoded["token_count"] = [len(ids) for ids in encoded["input_ids"]]
    encoded["labels"] = encoded["input_ids"]
    return encoded

def listDirectories(_dir,_matching=".*"):
    def excludesHddenFiles(_file: pathlib.Path): return (_file.is_dir() and  re.search(f"^.*{_matching}.*",_file.name) is not None) and (not _file.name.startswith('.'))
    def filterSysFiles(_iterator): return filter(lambda f: excludesHddenFiles(f) , _iterator )
    def _mapName(_filter): return map(lambda f: str(f) ,_filter)
    return list(_mapName( filterSysFiles(pathlib.Path(_dir).iterdir()) ))

def basename(path:str,remove_extension:bool=False)->str: return os.path.basename(path).split(".")[0] if remove_extension else os.path.basename(path)

def listFiles(_dir,_extension=".*$"):
    def excludesHddenFiles(_file): return (_file.is_file() and  re.search(f"{_extension}$",_file.name) is not None) and (not _file.name.startswith('.'))
    def filterSysFiles(_iterator): return filter(lambda f: excludesHddenFiles(f) , _iterator )
    def _mapName(_filter): return map(lambda f: str(f) ,_filter)
    return list(_mapName( filterSysFiles(pathlib.Path(_dir).iterdir()) ))

def is_target(config:dict,start_range:int, end_range:int, hidden_size:int)->bool:
    params = config["total_parameters"]
    h_size = config["configuration"]["hidden_size"]
    istarget = (start_range <= params <= end_range)
    istarget = istarget and (h_size >= hidden_size)
    return istarget

def terminate() -> None: os._exit(0)

def file2JsonOnject(filePath:str)->dict:
    return json.load(open(filePath,"r"))



def rm(target):
    try:
        __path:Path = Path(target)
        if __path.exists():
            if __path.is_dir() : shutil.rmtree(target)
            elif __path.is_file(): os.remove(target)
            elif __path.is_symlink(): __path.unlink(missing_ok=True)
    except Exception as e: print(str(e))

def mkdir(target):
    Path(target).mkdir(parents=True, exist_ok=True)

def printTotalRuntime(start,_message=None):
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message: message = f"{_message} completed in {int(minutes)} minutes, {int(seconds)} seconds"
    else: message = f"completed in {int(minutes)} minutes, {int(seconds)} seconds"
    print(message)

def format_size(size_in_bytes):
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_in_bytes < 1024.0:
            return f"{size_in_bytes:.2f} {unit}"
        size_in_bytes /= 1024.0
    return f"{size_in_bytes:.2f} PB"

def createDir(dir:str) : Path(dir).mkdir(parents=True, exist_ok=True)