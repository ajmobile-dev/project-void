#!/usr/bin/env python

import sys
from contextlib import contextmanager
import logging
import os

# Mask ROCM_HOME so PyTorch bypasses the ROCm initialization check entirely
os.environ.pop("ROCM_HOME", None)
# 1. Silence underlying Hugging Face / TRT-LLM verbose output
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
# 2. Force the standard logging framework to ignore warnings
logging.basicConfig(level=logging.ERROR)
logging.getLogger("transformers").setLevel(logging.ERROR)
#os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
#os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'

import signal

def handle_exit(sig, frame):
    print(f"signal {sig} received.")
    print(f"terminating {sig}")
    os._exit(0)

signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)
signal.signal(signal.SIGQUIT, handle_exit)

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
import warnings
#warnings.filterwarnings("ignore", category=UserWarning, message=".*Can't initialize NVML.*")

with ignore_stderr() and (warnings.catch_warnings()):
    warnings.simplefilter("ignore")

    import torch
    torch._logging.set_logs(all=logging.ERROR)
    torch.backends.cuda.enable_mem_efficient_sdp(False)
    torch.backends.cuda.enable_flash_sdp(False)
    import torch.utils.data

    from transformers.utils.logging import (disable_progress_bar, enable_progress_bar, set_verbosity_warning, set_verbosity_debug, set_verbosity_error, set_verbosity_info)
    disable_progress_bar()
    set_verbosity_error()

    from transformers import BatchEncoding, BitsAndBytesConfig, StoppingCriteria, StoppingCriteriaList
    from transformers import (AutoModelForCausalLM, AutoTokenizer, )
    from transformers import (BloomConfig, )
    from transformers import (GPT2Config, TextDataset, LlamaConfig, )
    from transformers import (PreTrainedTokenizerFast)
    from transformers import (Trainer, TrainingArguments, )
    from transformers import DynamicCache, pipeline, pipelines
    from transformers.trainer_pt_utils import AcceleratorConfig

    from accelerate import init_empty_weights
    from datasets import Dataset as Dataset


def setVerbosity(on: bool):
    if on:
        set_verbosity_info()
    else:
        set_verbosity_error()


'''
import tokenizers.trainers
    from tokenizers.models import BPE
    from tokenizers.trainers import BpeTrainer
    from tokenizers.pre_tokenizers import ByteLevel as ByteLevelPreTokenizer, Whitespace
    from tokenizers.decoders import ByteLevel as ByteLevelDecoder
    from tokenizers.models import WordPiece
    from tokenizers.trainers import WordPieceTrainer
    from tokenizers.normalizers import Lowercase, Sequence, NFD, StripAccents, NFKC
    from tokenizers import decoders
    from tokenizers.processors import TemplateProcessing
    from tokenizers import (Tokenizer)
    from trl import (SFTConfig, SFTTrainer)
    from peft import (LoraConfig)
'''