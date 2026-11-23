#!/usr/bin/env python

import json
import os
import pathlib
from pathlib import Path
import re
import shutil
import sys
import csv
import json



def tsv2dict(filepath:str)->list[dict]:
    return  list(csv.DictReader(open(sys.argv[1], mode='r', encoding='utf-8'), delimiter='\t'))
    #json.dump(data,fp=sys.stdout, indent=4)


def rename(src:str, dst:str): return shutil.move(src, dst)

def parent(path:str)->str: return str(Path(path).parent.resolve())

def list_files_sorted(path: str, extension: str, ascending: bool = False) -> list[str]:
    """
    Recursively finds all files matching a specific extension within a directory
    and sorts them by their file size.

    Args:
        path (str): The root directory path to start the recursive search.
        extension (str): The file extension to filter by (e.g., '.txt', 'jpg').
                         Case-insensitive and works with or without a leading dot.
        ascending (bool): If True, sorts files from smallest to largest.
                          If False (default), sorts from largest to smallest.

    Returns:
        list[str]: A list of absolute file paths matching the criteria, sorted by size.

    Raises:
        ValueError: If the provided path is not a valid directory.
    """
    root_dir = Path(path)
    if not root_dir.is_dir():
        raise ValueError(f"The path '{path}' is not a valid directory.")

    # Normalize extension to ensure it starts with a dot and is lowercase
    ext = extension.lower() if extension.startswith('.') else f".{extension.lower()}"

    # Collect matching files and their sizes
    file_list: list[tuple[Path, int]] = []

    # Use rglob for recursive searching
    for file_path in root_dir.rglob(f"*{ext}"):
        if file_path.is_file():
            try:
                # stat() can fail if a file is deleted or inaccessible during execution
                file_size = file_path.stat().st_size
                file_list.append((file_path, file_size))
            except OSError:
                # Skip files that cannot be accessed (e.g., permission issues)
                continue

    # Sort by size (the second element in the tuple)
    file_list.sort(key=lambda item: item[1], reverse=not ascending)

    # Return absolute paths as strings
    return [str(file[0].resolve()) for file in file_list]


def find_files(directory: str, extension: str) -> list[str]:
    """Recursively finds all files with a specific extension using pathlib.

    :param directory: The base path to start searching from.
    :param extension: The extension to look for (e.g., 'txt' or '.txt').
    :return: A list of absolute or relative string file paths.
    """
    # Normalize extension to ensure it starts with a dot
    ext_pattern = f"*.{extension.lstrip('.')}"

    # Use rglob to recursively match the pattern
    path_obj = Path(directory)
    return [str(file) for file in path_obj.rglob(ext_pattern) if file.is_file()]


# Example Usage:
# files = find_files_by_extension("/path/to/search", "json")
# print(files)


def find(dir_path: str, extenstion: str = "*") -> list[str]:
    extenstion = extenstion.replace("*.","*")
    """
    Recursively searches a directory for files matching a specific extension.

    :param dir_path: The root directory path to search.
    :param ext: The file extension to match (e.g., 'txt', 'py'). Defaults to '*' for all files.
    :return: A list of absolute or relative full path strings.
    """
    path = Path(dir_path)

    # Standardize the extension pattern for rglob
    # If extenstion is '*' or empty, match all files. Otherwise, match the extension.
    pattern = "*" if extenstion in ("*", "") else f"*.{extenstion.lstrip('.')}"

    # rglob recursively searches the directory; we filter to ensure only files are returned
    return [str(p.resolve()) for p in path.rglob(pattern)]



def recursive_find_files(dir_path: str, ext: str = "*", excludes:list=[]) -> list[str]:
    """
    Recursively searches a directory for files matching a specific extension.

    :param dir_path: The root directory path to search.
    :param ext: The file extension to match (e.g., 'txt', 'py'). Defaults to '*' for all files.
    :return: A list of absolute or relative full path strings.
    """
    path = Path(dir_path)

    # Standardize the extension pattern for rglob
    # If ext is '*' or empty, match all files. Otherwise, match the extension.
    pattern = "*" if ext in ("*", "") else f"*.{ext.lstrip('.')}"

    # rglob recursively searches the directory; we filter to ensure only files are returned
    return [str(p.resolve()) for p in path.rglob(pattern) if p.is_file() and is_included(os.fspath(p), excludes)]


def is_included(text:str, e:list)->bool:
    for _e in e:
        if _e.lower() in text.lower(): return False
    return True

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
    listing = list(_mapName( filterSysFiles(pathlib.Path(_dir).iterdir()) ))
    print(">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>",len(listing))
    return listing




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
    if isinstance(target,pathlib.Path): target.mkdir(parents=True, exist_ok=True)
    else: Path(target).mkdir(parents=True, exist_ok=True)
