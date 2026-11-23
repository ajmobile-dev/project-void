import ctypes

#print("start:", str(__file__).split("/")[-1].split(".")[0])
import subprocess
import os, sys, time

import colorama
# Initialize colorama and automatically reset colors after every print
colorama.init(autoreset=True)


import asyncio, aiofiles

__init_time = time.time()
import json
import pathlib
from fastapi import exception_handlers
from contextlib import contextmanager
from pathlib import Path
import re
import shutil
import signal
from functools import partial
from file_utils import *
from timing_utils import *
import requests
import bs4
import base64
import gc
from bs4 import *
import argparse
import Pyro5.api
import colorama
from string_utils import *
import importlib.util
import inspect
from typing import Any, Callable, Dict, List
import llama_cpp
import socket
import threading
#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################
# 1. Define a dummy callback function
def silent_log_callback(level, message, user_data): pass
# 2. Convert it to a C-compatible function pointer
log_callback = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)(silent_log_callback)
# 3. Register the callback to replace the standard logger
llama_cpp.llama_log_set(log_callback, ctypes.c_void_p())
#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################


# Initialize colorama and automatically reset colors after every print
colorama.init(autoreset=True)


#print(type(colorama.Style.BRIGHT),colorama.Fore.BLUE)
#print(colorama.Fore.RED + "This text is red!")
#print(colorama.Fore.GREEN + "This text is green!")
#print(colorama.Back.YELLOW + colorama.Fore.BLACK + "Black text on a yellow background!")


argumentParser = argparse.ArgumentParser()


async def load_single_file(filepath):
    async with aiofiles.open(filepath, mode='r') as f:
        content = await f.read()
        return content

def handle_exit(sig, frame):
    print(f"signal {sig} received.")
    print(f"terminating {sig}")
    os._exit(0)

signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
signal.signal(signal.SIGQUIT, handle_exit)

def print_yellow(text:str): print(colorama.Style.DIM + colorama.Fore.LIGHTYELLOW_EX + text + colorama.Fore.RESET)
def print_cyan(text:str): print(colorama.Style.BRIGHT + colorama.Fore.LIGHTCYAN_EX + text + colorama.Fore.RESET)
def print_blue(text:str): print(colorama.Style.BRIGHT + colorama.Fore.BLUE + text + colorama.Fore.RESET)
def print_green(text:str): print(colorama.Style.BRIGHT + colorama.Fore.LIGHTGREEN_EX + text + colorama.Fore.RESET)
def print_white(text:str): print(colorama.Style.BRIGHT + colorama.Fore.LIGHTWHITE_EX + text + colorama.Fore.RESET)

def in_yellow(text:str): return(colorama.Style.NORMAL + colorama.Fore.LIGHTYELLOW_EX + text + colorama.Fore.RESET)
def in_dimyellow(text:str): return(colorama.Style.DIM + colorama.Fore.LIGHTYELLOW_EX + text + colorama.Fore.RESET)
def in_cyan(text:str): return(colorama.Style.BRIGHT + colorama.Fore.LIGHTCYAN_EX + text + colorama.Fore.RESET)
def in_blue(text:str)->str: return(colorama.Style.BRIGHT + colorama.Fore.BLUE + text + colorama.Fore.RESET)
def in_green(text:str)->str: return(colorama.Style.BRIGHT + colorama.Fore.GREEN + text + colorama.Fore.RESET)
def in_ltgreen(text:str)->str: return(colorama.Style.BRIGHT + colorama.Fore.LIGHTGREEN_EX + text + colorama.Fore.RESET)
def in_red(text:str)->str: return(colorama.Style.BRIGHT + colorama.Fore.LIGHTRED_EX + text + colorama.Fore.RESET)
def in_white(text:str)->str: return(colorama.Style.BRIGHT + colorama.Fore.LIGHTWHITE_EX + text + colorama.Fore.RESET)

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


@contextmanager
def supress_messaging():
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



@contextmanager
def ignore_stderr():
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

'''
def readFile(filepath:str)->str: return open(filepath,"r").read().strip()

def readLines(filepath:str)->list[str]:
    return open(filepath,"r").read().splitlines()

def clean_filename(name:str)->str: return name.strip().replace(" - "," ").replace("(","").replace(")","").replace("[","").replace("[","").lower().replace(" ","-").strip()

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
'''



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

def clear_console(): os.system('cls' if os.name == 'nt' else 'clear')

#print("end:", str(__file__).split("/")[-1].split(".")[0])