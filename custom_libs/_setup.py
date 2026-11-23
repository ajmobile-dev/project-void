#!/usr/bin/env python

import os
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
import json
import sys
import time
from pathlib import Path
from datasets import Features, Value, load_dataset, Dataset, tqdm
from tokenizers.trainers import WordPieceTrainer, BpeTrainer
from transformers import AutoTokenizer, PreTrainedTokenizerFast
from tokenizers import decoders, normalizers
from tokenizers.models import BPE, WordPiece
from tokenizers.normalizers import NFKC
from tokenizers.processors import TemplateProcessing
from tokenizers.tokenizers import Tokenizer
from tokenizers.pre_tokenizers import ByteLevel as ByteLevelPreTokenizer, Whitespace
from tokenizers.decoders import ByteLevel as ByteLevelDecoder
from _functions import *


__pid = os.getpid()
_start_time = time.time()

tokenizer_directory:str="/python/tokenizer_builds/custom"
tokenizer_json_file:str=None
special_tokens_dict = { "unk_token":"_u.", "cls_token":"_c.", "sep_token":"_s.", "bos_token":"_b.", "eos_token":"_e.", "pad_token":"_p.", "mask_token":"_m."}
special_tokens = list(special_tokens_dict.values())
__keys = special_tokens_dict.keys()
special_tokens_map = []

__id=0
for key in __keys:
    special_tokens_map.append((special_tokens_dict[key],__id))
    __id+=1


new_features = Features({
    "text": Value("string"),
    "title": Value("string"),
})




def getProperty(name:str): return getProperties()[name]

def getProperties(): return readJson2Object("properties.json")

def readJson2Object(_filepath: str): return json.load(open(_filepath, "r"))

def tokenize_v1(data,_tokenizer,max_length:int):
    _outputs = _tokenizer(data["text"], return_tensors="pt", return_token_type_ids=False, truncation=True, padding="max_length", max_length=max_length)
    try: _outputs["labels"] = _outputs["input_ids"].copy()
    except Exception as e: _outputs["labels"] = _outputs["input_ids"].clone()
    return _outputs

def getTrainedTokenizer(_directory): return AutoTokenizer.from_pretrained(_directory)

def getTokenizerFilePath(_directory): return f"{_directory}/tokenizer.json"

def getTokenizedDataDir(_directory): return f"{_directory}/__tokenized_data"


def run_tokenizer(_prompt:str, tokenizer):
    input_ids = tokenizer.encode(_prompt)
    # (optional) see the actual subword strings matched to those ids
    tokens = tokenizer.convert_ids_to_tokens(input_ids)
    # 3. decode: convert numerical token ids back into readable text
    # by default, it preserves special architectural tokens like [cls] and [sep]
    decoded_with_special = tokenizer.decode(input_ids)
    # set skip_special_tokens=true to get clean, original text back
    decoded_clean = tokenizer.decode(input_ids, skip_special_tokens=True)
    return (
            f"original text: {_prompt}"
            f"token ids:     {input_ids}"
            f"subword tokens: {tokens}"
            f"decoded (with special tokens): {decoded_with_special}"
            f"decoded (clean text):           {decoded_clean}"
            )



def _run_tokenizer(_prompt:str, tokenizer):
    input_ids = tokenizer.encode(_prompt)
    # (optional) see the actual subword strings matched to those ids
    tokens = tokenizer.convert_ids_to_tokens(input_ids)
    # 3. decode: convert numerical token ids back into readable text
    # by default, it preserves special architectural tokens like [cls] and [sep]
    decoded_with_special = tokenizer.decode(input_ids)
    # set skip_special_tokens=true to get clean, original text back
    decoded_clean = tokenizer.decode(input_ids, skip_special_tokens=True)
    print(f"original text: {_prompt}")
    print(f"token ids:     {input_ids}")
    print(f"subword tokens: {tokens}\n")
    print(f"decoded (with special tokens): {decoded_with_special}")
    print(f"decoded (clean text):           {decoded_clean}")

def batch_iterator(dataset, batch_size):
    print("batch iterator ...")
    for i in range(0, len(dataset), batch_size):
        yield dataset[i: i + batch_size]["text"]


def batch_iterator_w_tqdm(dataset, batch_size):
    print("batch iterator ...")
    for i in tqdm(range(0, len(dataset), batch_size), desc="parsing data"):
        yield dataset[i: i + batch_size]["text"]


def iterable_dataset_batch_iterator(dataset, batch_size):
    batch = []
    for row in dataset:
        batch.append(row)
        if len(batch) == batch_size:
            yield batch
            batch = []
    if batch:  # Yield the remaining elements in the last batch
        yield batch


def createBPETokenizer(sts:dict):
    tokenizer = Tokenizer(BPE(unk_token=sts["unk_token"]))
    #tokenizer.normalizer = Sequence([NFKC()])
    tokenizer.normalizer = normalizers.Sequence([normalizers.NFD(), normalizers.StripAccents()])
    tokenizer.pre_tokenizer = ByteLevelPreTokenizer(add_prefix_space=False)
    tokenizer.decoder = ByteLevelDecoder()
    tokenizer.add_special_tokens(list(sts.values()))

    ___special_tokens = []
    for key in sts.keys():
        ___special_tokens.append((special_tokens_dict[key], len(___special_tokens)))

    _map = ___special_tokens
    _c1=sts["cls_token"]
    _s1=sts["cls_token"]
    ___single=f"{_c1} $A {_s1}"
    ___pair=f"{_c1} $A {_s1} $B:1 {_s1}:1"
    tokenizer.post_processor = TemplateProcessing(
        single=___single,
        pair=___pair,
        special_tokens=___special_tokens,
    )

    return tokenizer

def createWordPieceTokenizer(sts:dict):
    tokenizer = Tokenizer(WordPiece(unk_token=sts["unk_token"]))
    tokenizer.normalizer = NFKC()
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.decoder = decoders.WordPiece(prefix="##", cleanup=True)
    tokenizer.add_special_tokens(list(sts.values()))
    ___special_tokens = []
    for key in sts.keys():
        ___special_tokens.append((special_tokens_dict[key], len(___special_tokens)))
    _map = ___special_tokens
    ___single= sts["cls_token"]+" $A "+sts["sep_token"]
    ___pair=sts["cls_token"]+" $A "+sts["sep_token"]+" $B:1 "+sts["sep_token"]+":1"
    tokenizer.post_processor = TemplateProcessing(
        single=___single,
        pair=___pair,
        special_tokens=___special_tokens,
    )
    print(___single, ___pair, ___special_tokens)
    return tokenizer


def buildTokenizer(vocab_size, as_bpe_tokenizer:bool=True, corpus:list[str]=[]):
    global tokenizer_directory, tokenizer_json_file, tokenizer
    __start = time.time()
    print("kill command: kill -9", __pid)

    tokenizer_type = "bpe" if as_bpe_tokenizer else "wordpiece"
    print(f"creating {tokenizer_type}Tokenizer ...")
    __tokenizer__ = None
    if as_bpe_tokenizer:
        __tokenizer__ = createBPETokenizer(special_tokens_dict)
        trainer = BpeTrainer(show_progress=True, vocab_size=vocab_size,special_tokens=list(special_tokens_dict.values()))
    else:
        __tokenizer__ = createWordPieceTokenizer(special_tokens_dict)
        trainer = WordPieceTrainer(show_progress=True, min_frequency=2, vocab_size=vocab_size, special_tokens=list(special_tokens_dict.values()))



    if len(corpus)>0:
        __tokenizer__.train(corpus, trainer=trainer)


    tokenizer_directory = f"{tokenizer_directory}/{tokenizer_type}/{format_large_number(vocab_size).lower()}"
    tokenizer_json_file = f"{tokenizer_directory}/tokenizer.json"

    mkdir(tokenizer_directory)
    __tokenizer__.save(tokenizer_json_file)

    tokenizer = PreTrainedTokenizerFast(tokenizer_file=tokenizer_json_file)
    tokenizer.add_special_tokens(special_tokens_dict)
    custom_tokens = {"additional_special_tokens": ["<|turn_start|>", "<|turn_end|>"]}
    tokenizer.add_special_tokens(custom_tokens)
    # 3. Write the Jinja chat template using the new custom tokens
    # This formats user, system, and assistant messages safely.
    custom_chat_template = (
        "{%- for message in messages %}"
        "{{ '<|turn_start|>' + message['role'] + '\\n' + message['content'] + '<|turn_end|>' + '\\n' }}"
        "{%- endfor %}"
        "{%- if add_generation_prompt %}"
        "{{ '<|turn_start|>assistant\\n' }}"
        "{%- endif %}"
    )
    chat_template = (
        "{% for message in messages %}"
        "<|im_start|>{{ message['role'] }}\n{{ message['content'] }}<|im_end|>\n"
        "{% endfor %}"
        "{% if add_generation_prompt %}"
        "<|im_start|>assistant\n"
        "{% endif %}"
    )
    tokenizer.chat_template = custom_chat_template
    print("saving tokenizer ...", tokenizer_directory,  Path(tokenizer_json_file).name)
    tokenizer.save_pretrained(tokenizer_directory)
    del tokenizer, __tokenizer__
    return AutoTokenizer.from_pretrained(tokenizer_directory)



if __name__ == "__main__":
    _list = get_datasets_list()

    print(_list)


