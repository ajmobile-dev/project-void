#!/usr/bin/env python
from delores_paths import document
import os
import sys
from contextlib import contextmanager
import json
from typing import Literal
from typing import List
from pydantic import BaseModel, Field

import llama_cpp
from llama_cpp import *
import ctypes


all_emotions:list[str]= open(document("emotions.lst"),"r").read().splitlines()


# 1. Define your desired output structure using Pydantic
class jsonResponse(BaseModel):
    statement: str = Field(description="Output for the user to see.")

#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################
# A low-level file descriptor controller to muzzle underlying C++ library output strings
@contextmanager
def suppress_stdout_stderr():
    """A context manager that redirects stdout and stderr at the OS level."""
    # Open devnull
    devnull = os.open(os.devnull, os.O_RDWR)
    # Save the original file descriptors
    try:
        saved_stdout_fd = os.dup(1)
        saved_stderr_fd = os.dup(2)
    except Exception:
        # Fallback if dup fails in certain constrained environments
        yield
        return

    try:
        # Redirect stdout (1) and stderr (2) to devnull
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
        yield
    finally:
        # Restore original descriptors
        os.dup2(saved_stdout_fd, 1)
        os.dup2(saved_stderr_fd, 2)
        # Clean up
        os.close(saved_stdout_fd)
        os.close(saved_stderr_fd)
        os.close(devnull)


def silent_log_callback(level, message, user_data): pass
log_callback = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)(silent_log_callback)
llama_cpp.llama_log_set(log_callback, ctypes.c_void_p())
#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################