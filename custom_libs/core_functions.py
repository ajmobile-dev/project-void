#!/usr/bin/env python

import os
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
import gc
import json
import os
import pathlib
import re
import shutil
import signal
import time
from datetime import datetime
import warnings
from pathlib import Path

with (warnings.catch_warnings()):
    warnings.simplefilter("ignore")
    from logging import ERROR

    import torch
    torch._logging.set_logs(all=ERROR)
    torch.backends.cuda.enable_mem_efficient_sdp(False)
    torch.backends.cuda.enable_flash_sdp(False)
    from torch import device
    torch_device:device=torch.device("cuda" if torch.cuda.is_available() else "cpu")
    from transformers.utils.logging import (disable_progress_bar, enable_progress_bar, set_verbosity_warning,
                                            set_verbosity_debug, set_verbosity_error, set_verbosity_info)

    disable_progress_bar()
    set_verbosity_error()
    import transformers
    import torchaudio




def handle_exit(sig, frame):
    print(f"signal {sig} received.")
    print(f"terminating {sig}")
    os._exit(0)

signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
signal.signal(signal.SIGQUIT, handle_exit)


os.environ["WANDB_DISABLED"] = "True"

def clear_console(): os.system('cls' if os.name == 'nt' else 'clear')

def format_large_number(num):
    if abs(num) >= 1_000_000_000: return f"{num / 1_000_000_000:.1f}B"
    elif abs(num) >= 1_000_000: return f"{num / 1_000_000:.1f}M"
    elif abs(num) >= 1_000: return f"{num / 1_000:.1f}K"
    return str(num)



def play(_numpy_array, sample_rate):
        import sounddevice as sd
        sd.play(_numpy_array, sample_rate)
        sd.wait()
        sd.stop()
        sd._terminate()
        del sd

def readFile(filepath:str)->str: return open(filepath,"r").read().strip()
def readLines(filepath:str)->list[str]:
    return open(filepath,"r").read().splitlines()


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
def createDir(dir:str) : Path(dir).mkdir(parents=True, exist_ok=True)
def mkdir(target):
    Path(target).mkdir(parents=True, exist_ok=True)

def terminate() -> None: os._exit(0)

def is_target(config:dict,start_range:int, end_range:int, hidden_size:int)->bool:
    params = config["total_parameters"]
    h_size = config["configuration"]["hidden_size"]
    istarget = (start_range <= params <= end_range)
    istarget = istarget and (h_size >= hidden_size)
    return istarget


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


