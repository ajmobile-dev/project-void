#!/usr/bin/env python
import os
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
from transformers.utils.logging import (disable_progress_bar, set_verbosity_error, set_verbosity_info)

from DataSets import *
from _base_imports import *

disable_progress_bar()
set_verbosity_error()

def setVerbosity(on:bool):
    if on:
        set_verbosity_info()
    else:
        set_verbosity_error()

from transformers.trainer_pt_utils import AcceleratorConfig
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
from tokenizers import(Tokenizer)
from trl import (SFTConfig, SFTTrainer)
from peft import (LoraConfig)

from accelerate import init_empty_weights
import torch
import torch.utils.data

from transformers import (AutoModelForCausalLM, AutoTokenizer, )
from transformers import (BloomConfig, )
from transformers import (GPT2Config, TextDataset, LlamaConfig, )
from transformers import (PreTrainedTokenizerFast)
from transformers import (Trainer,TrainingArguments,)
from transformers import DynamicCache
from datasets import Dataset as Dataset

past_key_values = DynamicCache()

___tokenizer_max_length=1024



_debug=False
is_cuda = torch.cuda.is_available()
device = torch.device("cuda" if is_cuda else "cpu")
_use_cpu = not is_cuda
_fp16 = True
_bf16 = False

special_tokens_dict = { "unk_token":"<unk>", "cls_token":"<cls>", "sep_token":"<sep>", "bos_token":"<bos>", "eos_token":"<eos>", "pad_token":"<pad>", "mask_token":"<mask>"}
special_tokens = list(special_tokens_dict.values())
__keys = special_tokens_dict.keys()
special_tokens_map = []

__id=0
for key in __keys:
    special_tokens_map.append((special_tokens_dict[key],__id))
    __id+=1

llama__instruct_model_ids = [
                   "meta-llama/Llama-3.2-1B-Instruct"
                  ,"meta-llama/Llama-3.2-3B-Instruct"
                 ]

llama_model_ids = [
                    'meta-llama/Llama-3.1-8B'
                   ,"meta-llama/Llama-3.2-1B"
                  ,"meta-llama/Llama-3.2-3B"
                 ]
open_ai_model_ids = ["openai-community/gpt2"]

gemma_model_ids = ["google/recurrentgemma-2b-it"]

bloom_model_ids = [
                 "bigscience/bloom-560m"
                ,"bigscience/bloomz-560m"
                ,"bigscience/bloom-1b1"
                ,"bigscience/bloomz-1b1"
                ,"bigscience/bloom-1b7"
                ,"bigscience/bloomz-1b7"

]


_tokenizer_function_params = {
                            "return_tensors":"pt"
                            ,"return_token_type_ids":False
                            ,"truncation":True
                            ,"padding":"max_length"
                            ,"max_length":512
                            }

all_model_ids = bloom_model_ids + open_ai_model_ids + llama_model_ids + gemma_model_ids

def _device(): return device

def tokenizeFunction(data,_tokenizer):
    _outputs = _tokenizer(data["text"], **_tokenizer_function_params)
    try: _outputs["labels"] = _outputs["input_ids"].copy()
    except Exception as e: _outputs["labels"] = _outputs["input_ids"].clone()
    return _outputs


def mapDataset(dataset:Dataset,tokenizer, max_length:int=512, batch_size:int=1000)->Dataset:
    return dataset.map(
        lambda o: tokenizer(o["text"],
                            add_special_tokens=False,
                            return_token_type_ids=False,
                            return_tensors="pt",
                            padding="max_length",  # padding = "max_length" ~~~ Streaming often requires static shapes
                            max_length=max_length,
                            truncation=True
                            ),
        batched=True,
        batch_size=batch_size,
        remove_columns=dataset.column_names
    )

def newModelFromConfig(_config):
    with init_empty_weights():
        model = AutoModelForCausalLM.from_config(config=_config).to_empty(device=device)
    model.init_weights()
    model.tie_weights()
    if hasattr(_config,"model_directory"):
        _model_directory = getattr(_config,"model_directory")
        print(f"model saving to {_model_directory}")
        model.save_pretrained(_model_directory)
    return model





def createPreTrainedTokenizerFast2(tokenizer_json):
    return PreTrainedTokenizerFast(tokenizer_file=tokenizer_json, truncation=False, max_length=___tokenizer_max_length, return_overflowing_tokens=False, return_token_type_ids=False)

def trainBpeTokenizer(tokenizer,_special_tokens,dataset):
    def flatten(nested_list):
        for item in nested_list:
            if isinstance(item, list): yield from flatten(item)
            else: yield item

    """
    def batch_iterator(batch_size=1000):
        for i in range(0, len(dataset), batch_size):
            out = dataset[i: i + batch_size]["text"]
            if isinstance(out,list): yield from flatten(out)
            else: yield out
    """
    trainer = BpeTrainer(
        vocab_size=250680,
        min_frequency=2,
        initial_alphabet=ByteLevelPreTokenizer.alphabet(),
        special_tokens=_special_tokens,
    )
    print("training tokenizer...")
    tokenizer.train_from_iterator(batch_iterator(dataset), trainer=trainer)


def create_TrainedPretrainedTokenizer( special_tokens_dict:dict, ___vocab_size:int, tokenizer_file: str, dataset:Dataset, _batch_size=10000):
    __tokenizer_time = time.time()
    tokenizer = createBPETokenizer(tokenizer_file)
    del tokenizer
    tokenizer = PreTrainedTokenizerFast(tokenizer_file=tokenizer_file, **special_tokens_dict)

    ___model_directory = str(pathlib.Path(tokenizer_file).parent.resolve())

    print(f"tokenizer for {___model_directory} created & training on {len(dataset)} dataset entries...")
    tokenizer = tokenizer.train_new_from_iterator(vocab_size=___vocab_size, text_iterator=batch_iterator(dataset,_batch_size))
    tokenizer.save_pretrained(___model_directory)
    print(tokenizer_file, " is ", format_size(getFileSize(tokenizer_file)))
    printTotalRuntime(__tokenizer_time,f"tokenizer for {___model_directory} created & trained on {len(dataset)} dataset entries")
    return tokenizer

def create_PretrainedTokenizer(special_tokens_dict:dict, tokenizer_file: str):
    __tokenizer_time = time.time()
    ___model_directory = str(pathlib.Path(tokenizer_file).parent.resolve())
    tokenizer = createBPETokenizer(tokenizer_file)
    del tokenizer
    tokenizer = PreTrainedTokenizerFast(tokenizer_file=tokenizer_file, **special_tokens_dict)
    tokenizer.save_pretrained(___model_directory)
    print(tokenizer_file, " is ", format_size(getFileSize(tokenizer_file)))
    return tokenizer

def train_PretrainedTokenizer( __tokenizer, tokenizer_file: str, ___vocab_size:int, dataset:Dataset):
    __tokenizer_time = time.time()
    ___model_directory = str(pathlib.Path(tokenizer_file).parent.resolve())
    print(f"tokenizer from {___model_directory} is training on {len(dataset)} dataset entries...")
    __tokenizer = __tokenizer.train_new_from_iterator(vocab_size=___vocab_size, text_iterator=batch_iterator(dataset))
    print(f"__tokenizer.save_pretrained({___model_directory})...")
    __tokenizer.save_pretrained(___model_directory)
    print(tokenizer_file, " is ", format_size(getFileSize(tokenizer_file)))
    printTotalRuntime(__tokenizer_time,f"tokenizer for {___model_directory} trained on {len(dataset)} dataset entries")
    return __tokenizer

def trainEmptyTokenizer(tokenizer, vocab_size:int, model_directory: str):
    empy_data: list = []
    def _iterator(batch_size=1000):
        for i in range(0, len(empy_data), batch_size):
            yield empy_data[i: i + batch_size]

    ___tokenizer_file = f"{model_directory}/tokenizer.json"
    print(f"tokenizer from {model_directory} is training on empty entries...")
    tokenizer = tokenizer.train_new_from_iterator(vocab_size=vocab_size,text_iterator=_iterator())
    tokenizer.save_pretrained(model_directory)
    print("****\t tokenizer length is ", len(tokenizer))
    print("****\t",___tokenizer_file, " is ", format_size(getFileSize(___tokenizer_file)))
    return tokenizer



def trainTokenizer(tokenizer, ___vocab_size:int, batchSize:int, dataset:Dataset, model_directory: str):
    __tokenizer_time = time.time()
    ___tokenizer_file = f"{model_directory}/tokenizer.json"
    print(f"tokenizer from {model_directory} is training on dataset entries...")
    if isinstance(dataset,IterableDataset):
        tokenizer = tokenizer.train_new_from_iterator(
                 vocab_size=___vocab_size
                ,text_iterator=dataset)
    else:
        tokenizer = tokenizer.train_new_from_iterator(vocab_size=___vocab_size,
                                                  text_iterator=batch_iterator(dataset, batchSize))


    print(f"__tokenizer.save_pretrained({model_directory})...")
    tokenizer.save_pretrained(model_directory)
    print("****\t tokenizer length is ", len(tokenizer))
    print("****\t",___tokenizer_file, " is ", format_size(getFileSize(___tokenizer_file)))
    printTotalRuntime(__tokenizer_time,f"tokenizer for {model_directory} trained on dataset entries")
    return tokenizer

def trainTokenizerLooped(tokenizer, ___vocab_size:int, batchSize:int, dataset:Dataset, model_directory: str):
    print(f"tokenizer from {model_directory} is training on {len(dataset)} dataset entries...")
    tokenizer = tokenizer.train_new_from_iterator(vocab_size=___vocab_size, text_iterator=batch_iterator(dataset,batchSize))
    print("****\t tokenizer length is ", len(tokenizer))
    return tokenizer

def saveTokenizer(tokenizer, model_directory: str):
    ___tokenizer_file = f"{model_directory}/tokenizer.json"
    print(f"__tokenizer.save_pretrained({model_directory})...")
    tokenizer.save_pretrained(model_directory)
    print("****\t tokenizer length is ", len(tokenizer))
    print("****\t", ___tokenizer_file, " is ", format_size(getFileSize(___tokenizer_file)))

def train_no_batch_PretrainedTokenizer( __tokenizer, tokenizer_file: str, ___vocab_size:int, dataset:Dataset):
    ___model_directory = str(pathlib.Path(tokenizer_file).parent.resolve())
    __tokenizer = __tokenizer.train_new_from_iterator(vocab_size=___vocab_size, text_iterator=dataset)
    __tokenizer.save_pretrained(___model_directory)
    return __tokenizer

def create_saveBPETokenizer(file: str):
    tokenizer = createBPETokenizer()
    pathlib.Path(file).parent.mkdir(parents=True, exist_ok=True)
    tokenizer.save(file)
    return tokenizer

def saveBPETokenizer(file: str):
    tokenizer = createBPETokenizer()
    pathlib.Path(file).parent.mkdir(parents=True, exist_ok=True)
    tokenizer.save(file)
    del tokenizer

def saveWordPieceTokenizer(file: str):
    tokenizer = createWordPieceTokenizer(file)
    pathlib.Path(file).parent.mkdir(parents=True, exist_ok=True)
    tokenizer.save(file)
    del tokenizer

def __old__createBPETokenizer(unk_:str=None):
    tokenizer = Tokenizer(BPE() if unk_ is None else BPE(unk_token=unk_))
    tokenizer.pre_tokenizer = ByteLevelPreTokenizer()
    tokenizer.decoder = ByteLevelDecoder()
    tokenizer.normalizer = Sequence([
        NFKC(),          # Unicode normalization compatibility
        Lowercase(),     # Convert text to lowercase
        StripAccents()   # Remove accents (e.g., café -> cafe)
    ])

    tokenizer.post_processor = TemplateProcessing(
        # Format for a single text sequence: [CLS] text [SEP]
        single="[CLS] $A [SEP]",

        # Format for a pair of text sequences (e.g., Next Sentence Prediction):
        # [CLS] textA [SEP] textB [SEP]
        # The ":1" syntax assigns a different token_type_id to the second sentence
        pair="[CLS] $A [SEP] $B:1 [SEP]:1",

        # Map the template string literals to their numerical vocabulary IDs
        special_tokens=[
            ("[CLS]", tokenizer.token_to_id("[CLS]")),
            ("[SEP]", tokenizer.token_to_id("[SEP]")),
        ],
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
    ___single=f"{sts["cls_token"]} $A {sts["sep_token"]}"
    ___pair=f"{sts["cls_token"]} $A {sts["sep_token"]} $B:1 {sts["sep_token"]}:1"
    tokenizer.post_processor = TemplateProcessing(
        single=___single,
        pair=___pair,
        special_tokens=___special_tokens,
    )
    print(___single, ___pair, ___special_tokens)
    return tokenizer




def createBPETokenizer(sts:dict):
    tokenizer = Tokenizer(BPE(unk_token=sts["unk_token"]))
    tokenizer.normalizer = Sequence([NFKC()])
    # 3. Apply ByteLevel here to safely map bytes to readable symbols
    tokenizer.pre_tokenizer = ByteLevelPreTokenizer(add_prefix_space=False)
    # 4. Use the matching decoder to revert those symbols back to text
    tokenizer.decoder = ByteLevelDecoder()
    """
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.pre_tokenizer = ByteLevel()
    tokenizer.decoder = ByteLevelDecoder()
    tokenizer.normalizer = Sequence([
        NFKC(),          # Unicode normalization compatibility
        Lowercase(),     # Convert text to lowercase
        StripAccents()   # Remove accents (e.g., café -> cafe)
    ])
    """

    tokenizer.add_special_tokens(list(sts.values()))

    ___special_tokens = []
    for key in sts.keys():
        ___special_tokens.append((special_tokens_dict[key], len(___special_tokens)))

    _map = ___special_tokens
    ___single=f"{sts["cls_token"]} $A {sts["sep_token"]}"
    ___pair=f"{sts["cls_token"]} $A {sts["sep_token"]} $B:1 {sts["sep_token"]}:1"
    tokenizer.post_processor = TemplateProcessing(
        # Format for a single text sequence: [CLS] text [SEP]
        single=___single,
        # Format for a pair of text sequences (e.g., Next Sentence Prediction):
        # {sts["cls_token"]} textA [SEP] textB [SEP]
        # The ":1" syntax assigns a different token_type_id to the second sentence
        pair=___pair,
        # Map the template string literals to their numerical vocabulary IDs
        special_tokens=___special_tokens,
    )

    print(___single, ___pair, ___special_tokens)
    return tokenizer
"""
def createWordPieceTokenizer(tokenizer_file:str):
    tokenizer = Tokenizer(WordPiece())
    tokenizer.normalizer = Sequence([NFD(), Lowercase(), StripAccents()])
    # Split raw text into initial word units based on whitespace and punctuation
    tokenizer.pre_tokenizer = Whitespace()
    return tokenizer
"""
def createPretrainedTokenizer(special_tokens_dict:dict, tokenizer_file: str):
    __tokenizer_time = time.time()
    ___model_directory = str(pathlib.Path(tokenizer_file).parent.resolve())
    saveBPETokenizer(tokenizer_file)
    tokenizer = PreTrainedTokenizerFast(tokenizer_file=tokenizer_file, **special_tokens_dict)
    tokenizer.save_pretrained(___model_directory)
    print(tokenizer_file, " is ", format_size(getFileSize(tokenizer_file)))
    return tokenizer

def createTrainedWordPieceTokenizer(special_tokens_dict:dict, tokenizer_file: str, _vocab_size:int, batch_size:int, dataset:Dataset):
    __tokenizer_time = time.time()
    ___model_directory = str(pathlib.Path(tokenizer_file).parent.resolve())
    tokenizer = Tokenizer(WordPiece(unk_token=special_tokens_dict["unk_token"]))
    tokenizer.add_special_tokens(list(special_tokens_dict.values()))
    # 2. Configure the Preprocessing Pipeline
    # Clean text by lowercasing and stripping accents before it gets split
    tokenizer.normalizer = Sequence([NFD(), Lowercase(), StripAccents()])
    # Split raw text into initial word units based on whitespace and punctuation
    tokenizer.pre_tokenizer = Whitespace()
    # 5. Configure Post-Processing (Template Formatting)
    # Automatically append cls_token at the start and sep_token at the end of sequences
    tokenizer.post_processor = TemplateProcessing(
        single=f"{special_tokens_dict["cls_token"]} $A {special_tokens_dict["sep_token"]}",
        pair=f"{special_tokens_dict["cls_token"]} $A {special_tokens_dict["sep_token"]} $B:1",
        special_tokens=[
            (f"{special_tokens_dict["cls_token"]}", tokenizer.token_to_id(f"{special_tokens_dict["cls_token"]}")),
            (f"{special_tokens_dict["sep_token"]}", tokenizer.token_to_id(f"{special_tokens_dict["sep_token"]}")),
        ],
    )
    trainer = WordPieceTrainer(vocab_size=_vocab_size, special_tokens=list(special_tokens_dict.values()))
    # Train the model on our data
    print(f"training tokenizer on {len(dataset)} dataset entries ...")
    tokenizer.train_from_iterator(iterator=batch_iterator(dataset,batch_size), trainer=trainer, length=len(dataset))
    print(f"trained tokenizer on {len(dataset)} dataset entries.")
    mkdir(___model_directory)
    tokenizer.save(tokenizer_file)
    del tokenizer
    tokenizer = PreTrainedTokenizerFast(tokenizer_file=tokenizer_file, **special_tokens_dict)
    tokenizer.save_pretrained(___model_directory)
    print(tokenizer_file, " is ", format_size(getFileSize(tokenizer_file)))
    return tokenizer

def modConfig(_config, hidden_size:int, num_layers:int,num_attention_heads:int, vocab_size:int=250000, model_max_length:int=2048, max_position_embeddings:int=2048):
    if hasattr(_config, "hidden_size"): setattr(_config, "hidden_size", hidden_size)
    if hasattr(_config, "num_layers"): setattr(_config, "num_layers", num_layers)
    if hasattr(_config, "num_hidden_layers"): setattr(_config, "num_hidden_layers", num_layers)
    if hasattr(_config, "num_attention_heads"): setattr(_config, "num_attention_heads", num_attention_heads)
    setattr(_config, "vocab_size", vocab_size)
    setattr(_config, "model_max_length", model_max_length)
    setattr(_config, "max_position_embeddings", max_position_embeddings)

def newGPT2Config(**___config): return GPT2Config(dtype=torch.bfloat16, config=___config)
def newBloomConfig(**___config): return BloomConfig(dtype=torch.bfloat16, config=___config)
def newLlamaConfig(**___config): return LlamaConfig(dtype=torch.bfloat16, config=___config)

def copyConfiguredTokenizer(model_id: str,model_dir: str):
    file = f"{model_dir}/tokenizer.json"
    src = AutoTokenizer.from_pretrained(model_id)
    #clearTokenizerVocab(file)
    if "llama" in model_dir: src.save_pretrained(model_dir)
    else: pass
    gc.collect()
    tokenizer = PreTrainedTokenizerFast(tokenizer_file=file)
    tokenizer.add_special_tokens(src.special_tokens_map)
    del src
    gc.collect()
    if tokenizer.pad_token is None: tokenizer.pad_token = tokenizer.eos_token
    return tokenizer

def newTextDataset(file,tokenizer,block_size=128):  return TextDataset(tokenizer=tokenizer,file_path=file,block_size=block_size) # block_size=128 The sequence length to feed the model

def isQuantizedModel(model):
    try: return model.config.quantization_config is not None
    except: return False

def newTrainer(model,tokenized_dataset,data_collator,model_directory):
    return Trainer(
        model=model,
        args= TrainingArguments(
            output_dir=model_directory,
            overwrite_output_dir=True,
            num_train_epochs=1,
            per_device_train_batch_size=2,
            save_strategy="no",
            save_steps=0,
            save_total_limit=0,
            logging_steps=10,
            learning_rate=2e-5,
            weight_decay=0.01,
            push_to_hub=False, # Set to True to upload your model
        ),
        train_dataset=tokenized_dataset,
        data_collator=data_collator,
    )
def get_linear_layers(model): return [name for name, module in model.named_modules() if isinstance(module, torch.nn.Linear)]

def newQuantizedTrainer(model,tokenizer,tokenized_dataset,model_directory,target_modules:list=[]):
    return SFTTrainer(
        model=model,
        train_dataset=tokenized_dataset,
        peft_config=LoraConfig(
            r=16,
            lora_alpha=32,
            target_modules=target_modules,  # Add more for better quality
            lora_dropout=0.05,
            bias="none",
            task_type="CAUSAL_LM"
        ),
        processing_class=tokenizer,
        args = SFTConfig(
            use_cpu=_use_cpu,
            fp16=_fp16,
            bf16=_bf16,
            output_dir=model_directory,
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            max_length=1024,
            learning_rate=5e-4,
            max_steps=1,
            logging_steps=10,
            dataset_text_field="text",  # Point this to your processed text column
            save_strategy="no",
            disable_tqdm=False,  # Set to True to hide the bar
            report_to="none"
        ),
    )
