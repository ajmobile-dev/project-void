#!/usr/bin/env python
_debug=False
import time
from itertools import islice
def printTotalRuntime(start,_message=None, _color:str="white")->None:
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message: message = f"{_message} completed in {int(minutes)} minutes, {int(seconds)} seconds"
    else: message = f"completed in {int(minutes)} minutes, {int(seconds)} seconds"
    color_print(message,_color)


import signal
import sys
import psycopg2
__start = time.time()
__import_time=__start

import os

def handle_exit(sig, frame):
    print(f"signal {sig} received.")
    print(f"terminating {sig}")
    os._exit(0)
signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)


del __import_time
__import_time=time.time()

import datasets
from datasets import (concatenate_datasets,Dataset,interleave_datasets,load_dataset, )
from datasets.iterable_dataset import IterableDataset
import copy
import importlib
import inspect
import json
import linecache
import pathlib
from pathlib import Path
import pkgutil
import Pyro5.api
import gc
import re
import requests
import shutil
import socket
import pyarrow.feather as pyarrow_feather
import pyarrow as pyarrow
from genson import SchemaBuilder
from pympler import asizeof
from numerize.numerize import numerize
import string
from tqdm import tqdm
from jproperties import Properties
from termcolor import colored
import multiprocess
#multiprocess.set_start_method("spawn", force=True)


#print(colored("_base_imports", "green", attrs=["bold"]))
#print(colored("loading ...", "green", attrs=["bold"]))
#print(colored("starting", "white", attrs=["bold"]))
from accelerate import init_empty_weights
#from optimum.quanto import(quantize,freeze,qint4)

twenty_percent:float=.2
ten = 10
one_hundred = ten * ten
one_thousand = one_hundred * ten
ten_thousand = one_thousand * ten
one_hundred_thousand = ten_thousand * ten
one_million = one_hundred_thousand * ten
ten_million = one_million * ten
one_hundred_million = ten_million * ten
one_billion = one_hundred_million * ten

local_host="0.0.0.0"


start_tcp_port_range = 9000
end_tcp_port_range = start_tcp_port_range + 1000
port_range = list(range(start_tcp_port_range, end_tcp_port_range))

default_aws_region="eu-south-2"






# FUNCTIONS


def color_print(_text:str, _color:str="white"): print(colored(_text, _color, attrs=["bold"]))

def twentyPercentOf(v:int)->int: return int(v*twenty_percent)
def list_files_recursive(dirpath):
	return [str(p) for p in Path(dirpath).rglob("*") if p.is_file()]

def _dict2dataset(_d:dict,col_name:str,to_colname:str="text")-> Dataset:
    return Dataset.from_dict({to_colname : _d[col_name]})

def _exit(): os._exit(0)

def getProperties(filename):
    configs = Properties()
    configs.load(open(filename, "rb"))
    return configs


def cleanString(string:str)->str: return re.sub(r'[^\w\s]', '', string)

def formatNumeric(number:int)-> str: return numerize(number)

def is_connected():
    try:
        # Connect to Google's public DNS server on port 53
        # Set a short timeout so your script doesn't hang
        socket.setdefaulttimeout(3)
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("8.8.8.8", 53))
        return True
    except socket.error:
        return False

def get_model_trainable_parameters(model):
    return format_large_number(model.num_parameters(only_trainable=True))




def _inference(_prompt,pipe, model_id):
    _start = time.time()
    print(f"inferencing {model_id} ...")
    result = pipe(_prompt, max_length=100)
    print(result[0]['generated_text'])
    printTotalRuntime(_start, f"inferencing {model_id}")


def format_size(size_in_bytes):
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_in_bytes < 1024.0:
            return f"{size_in_bytes:.2f} {unit}"
        size_in_bytes /= 1024.0
    return f"{size_in_bytes:.2f} PB"


def getdataset_range(id,start:int,end:int):
    dataset = None
    _split=f"train[{start}:{end}]"
    if "wikitext" in id: dataset = load_dataset("wikitext",id, split=_split)
    else: dataset = load_dataset(id, split=_split)
    if ("text" not in dataset.column_names) and ("data" in dataset.column_names):
        dataset = dataset.rename_column("data", "text")
    return dataset

def renameColumn(dataset,original_column_name,new_column_name):
    if (new_column_name not in dataset.column_names) and (original_column_name in dataset.column_names):
       return dataset.rename_column(original_column_name, new_column_name)
    else: return dataset

def splitDataset(dataset, batch_size=20):
    length = len(dataset)
    end = batch_size
    _split = []
    expected = int(length/batch_size) + (1 if (length%batch_size) > 0 else 0)
    for start in range(0, length, batch_size):
        remaining = length - start
        if batch_size > remaining:
            end = start + remaining
        _split.append(dataset.select(range(start,end)))
        end+=batch_size
        #print(len(_split), "/",expected)
    return _split

def split_Dataset(id, batch_size):
    length = len(getDataset(id)["text"])
    end = batch_size
    _split = []
    expected = int(length/batch_size) + (1 if (length%batch_size) > 0 else 0)
    for start in range(0, length, batch_size):
        remaining = length - start
        if batch_size > remaining:  end = start + remaining
        _split.append(getdataset_range(id, start, end))
        print(len(_split), "/",expected)
        end+=batch_size
    return _split

def getDataset(id):
    dataset = None
    if "wikitext" in id: dataset = load_dataset("wikitext",id, split="train")
    else: dataset = load_dataset(id, split="train")
    dataset = renameColumn(dataset,"data", "text")
    return dataset

def partialTrainDataset(id,_percentage:str=".001"):
    dataset = None
    if "wikitext" in id: dataset = load_dataset("wikitext",id, split=f"train[:{_percentage}%]")
    else: dataset = load_dataset(id, split="train")
    return dataset

def byContext(question, context):
    return  [
    {"role": "system", "content": "Follow the instructions. If you don't know the answer, say \"I dont' know.\""},
    {"role": "system", "content": f"Context: {context}"},
    {"role": "user", "content": f"{question}"},
]


def listFiles(_dir,_extension=".*"):
    def excludesHddenAndSymlinks(_file): return (_file.is_file() and  re.search(f"\\.{_extension}$",_file.name) is not None) and (not _file.name.startswith('.')) and (not _file.is_symlink())
    def filterSysFiles(_iterator): return filter(lambda f: excludesHddenAndSymlinks(f) , _iterator )
    def _mapName(_filter): return map(lambda f: str(f) ,_filter)
    return list(_mapName( filterSysFiles(pathlib.Path(_dir).iterdir()) ))

def listDirectories(_dir,_matching=".*"):
    def excludesHddenAndSymlinks(_file: pathlib.Path): return (_file.is_dir() and  re.search(f"^.*{_matching}.*",_file.name) is not None) and (not _file.name.startswith('.')) and (not _file.is_symlink())
    def filterSysFiles(_iterator): return filter(lambda f: excludesHddenAndSymlinks(f) , _iterator )
    def _mapName(_filter): return map(lambda f: str(f) ,_filter)
    return list(_mapName( filterSysFiles(pathlib.Path(_dir).iterdir()) ))

def clear_console(): os.system('cls' if os.name == 'nt' else 'clear')



def path(_path): return pathlib.Path(_path)
def exists(_path): return path(_path).exists()
def parent(_path): return path(_path).parent


def get_linear(model): return model.transformer.h[0].self_attention.query_key_value
def get_linearType(model): return type(get_linear(model)).__name__
def print_linearType(model): print(get_linearType(model))

def rm(target):
    try:
        if path(target).exists():
            if path(target).is_dir() : shutil.rmtree(target)
            elif path(target).is_file(): os.remove(target)
            print(f"deleted {target}")
    except Exception as e: print(str(e))

def mkdir(target):
    path(target).mkdir(parents=True, exist_ok=True)
    print(f"created directory(ies) {target}.")

def touch(target):
    mkdir(parent(target))
    path(target).touch()

def getFileSize(filepath): return pathlib.Path(filepath).stat().st_size
def saveFile(_txt,_filepath):
    with open(_filepath, "w") as out: out.write(_txt)

def printError(mssg) : print(f"\033[31m{mssg}\033[0m")


def purge_non_ascii_str(data):
    """Recursively removes non-ASCII characters from dicts, lists, and strings."""
    if isinstance(data, dict):
        return {purge_non_ascii_str(k): purge_non_ascii_str(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [purge_non_ascii_str(item) for item in data]
    elif isinstance(data, str):
        # Encode to ASCII while ignoring non-ASCII characters, then decode back
        return data.encode('ascii', 'ignore').decode('ascii')
    return data

def purge_non_ascii_obj(obj):
    """Recursively removes non-ASCII characters from string keys and values."""
    if isinstance(obj, dict):
        return {
            purge_non_ascii_obj(k): purge_non_ascii_obj(v)
            for k, v in obj.items()
        }
    elif isinstance(obj, list):
        return [purge_non_ascii_obj(element) for element in obj]
    elif isinstance(obj, str):
        # Convert to ASCII bytes, ignore errors, and decode back to string
        return obj.encode('ascii', 'ignore').decode('ascii')
    else:
        return obj

def println(value,_filepath) : print(value,file=open(_filepath,"a"))

def append_file(value,_filepath) : println(value,_filepath)

def write_file(value,_filepath) : print(value,file=open(_filepath,"w"))

def get_json_schema_string(filepath):
    # Initialize the builder and add the data
    builder = SchemaBuilder()
    builder.add_object(json.load(fp=open(filepath, "r")))
    # Obtain the schema as a Python dictionary
    json_schema = builder.to_schema()
    # Print the schema nicely formatted
    return jsonObject2String(json_schema)

def get_json_schema(filepath):
    # Initialize the builder and add the data
    builder = SchemaBuilder()
    builder.add_object(json.load(fp=open(filepath, "r")))
    # Obtain the schema as a Python dictionary
    json_schema = builder.to_schema()
    # Print the schema nicely formatted
    return json_schema

def jsonObject2String(obj): return json.dumps(obj, indent=4)

def readJsonObject(_filepath:str): return json.load(open(_filepath,"r"))
def writeJsonObject(_obj, _filepath:str): json.dump(_obj, open(_filepath, "w"))

def find_all_files(dirpath) :
    return [str(p) for p in pathlib.Path(dirpath).rglob('*') if p.is_file()]

def find_all_files_filter(dirpath,pattern:str="*") :
    return [str(p) for p in pathlib.Path(dirpath).rglob(pattern) if p.is_file()]

def readFile(_filepath):
    with open(_filepath, 'r') as file: return file.read()

def readLines(_filepath):
    with open(_filepath, 'r') as file: return file.read().splitlines()

def toFilePath(path1:str,path2:str): return os.path.join(path1,path2)


def query_results(_query="select 1"):
    _results = []
    # use context managers to ensure connection & cursor closure
    with psycopg2.connect(dbname="root",user="root",password="",host="0.0.0.0",port="5432") as conn:
        with conn.cursor() as cur:
            cur.execute(_query)
            for row in cur.fetchall():
                _results.append(row[0])
    return _results

def query_result(_query="select 1"):
    _results = []
    # use context managers to ensure connection & cursor closure
    with psycopg2.connect(dbname="root",user="root",password="",host="0.0.0.0",port="5432") as conn:
        with conn.cursor() as cur:
            cur.execute(_query)
            for row in cur.fetchall(): _results.append(row)
    return _results[-1][-1]



def getDatasetQuery(_query="select 1"):
    return datasets.Dataset.from_list(query_result(_query))

def toDataset(data):  return datasets.Dataset.from_list(data)

def format_large_number(num):
    if abs(num) >= 1_000_000_000: return f"{num / 1_000_000_000:.1f}B"
    elif abs(num) >= 1_000_000: return f"{num / 1_000_000:.1f}M"
    elif abs(num) >= 1_000: return f"{num / 1_000:.1f}K"
    return str(num)

def has_Weights(_model): return any(p.numel() > 0 for p in _model.parameters())
def get_ParameterCount(_model): return format_large_number(_model.num_parameters())
def get_ParameterCountString(_model): return f"{_model.num_parameters() / 1e9:.2f}B"
def print_ParameterCount(_model): print(f"model parameter count::: {get_ParameterCount(_model)} ~ {get_ParameterCountString(_model)}")

async def hasWeights(_model): return any(p.numel() > 0 for p in _model.parameters())
async def getParameterCount(_model): return _model.num_parameters()
async def getParameterCountString(_model): return f"{_model.num_parameters() / 1e9:.2f}B"

