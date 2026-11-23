import logging, warnings
import os, sys
from contextlib import contextmanager

with (warnings.catch_warnings()):
    warnings.simplefilter("ignore")
    import torch
    torch._logging.set_logs(all=logging.ERROR)
    from transformers.utils.logging import (disable_progress_bar, enable_progress_bar, set_verbosity_warning, set_verbosity_debug, set_verbosity_error, set_verbosity_info)
    disable_progress_bar()
    set_verbosity_error()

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

@contextmanager
def ignore_stderr_2():
    try:
        yield
    finally:
        pass
