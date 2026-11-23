
from datasets import Dataset, DatasetDict, concatenate_datasets, load_dataset, load_from_disk, interleave_datasets
from datasets.iterable_dataset import IterableDataset
from datasets import Features, Value
from transformers.tokenization_utils_base import BatchEncoding

import gc,os, json
from tqdm import tqdm

#pretrain_datasets:dict ={
    #"bookcorpusopen": {"path": "lucadiliello/bookcorpusopen"},
    #"openwebtext": { "path": "Skylion007/openwebtext"},
    #"falcon": { "path": "tiiuae/falcon-refinedweb"},

#}

pretrain_datasets:list[dict] = \
[
    {"name": "wikipedia/en.wiki.train.tokens",  "count": 50351942},
    {"name": "wikipedia/en.wiki.test.tokens", "count": 3559},
    {"name": "wikipedia/en.wiki.valid.tokens",  "count": 3960},
    {"name": "lucadiliello/bookcorpusopen",  "count": 17868},
    {"name": "Skylion007/openwebtext", "count":  8013769}
]

pretrain_datasets_dict:dict= {e["name"]: e["count"] for e in pretrain_datasets}


data_targets:dict = {
    "blimp": { "path": "nyu-mll/blimp", "name" : "complex_NP_island", "split":"train", "streaming": True },
    "logicnli": { "path": "tasksource/LogicNLI", "name" : "default", "split":"train", "streaming": True },
    "fineweb-edu": { "path": "HuggingFaceFW/fineweb-edu", "name" : "default", "split":"train", "streaming": True },
    "openbmb"   :{ "path": "openbmb/UltraChat", "name" : "default", "split":"train", "streaming": True },
    "fineweb.cc-main": {"path": "HuggingFaceFW/fineweb", "name": "CC-MAIN-2013-20", "split": "train", "streaming": True}
}

models:dict = {
    "llama":"meta-llama/Llama-3.2-1B-Instruct",
    "gpt2":"openai-community/gpt2",
    "gemma":"google/recurrentgemma-2b-it",
    "bloom":"bigscience/bloomz-1b7"
}


_targets:dict = {
    "blimp": { "path": "nyu-mll/blimp", "name" : "complex_NP_island"},
    "logicnli": { "path": "tasksource/LogicNLI", "name" : "default"},
    "fineweb-edu": { "path": "HuggingFaceFW/fineweb-edu", "name" : "default"},
    "openbmb"   :{ "path": "openbmb/UltraChat", "name" : "default"},
    "fineweb.cc-main": {"path": "HuggingFaceFW/fineweb", "name": "CC-MAIN-2013-20"}
}



#cols = get_dataset_column_names(_targets["openbmb"])
#len = get_dataset_size(_targets["openbmb"])
#print(len)
#


def file2BatchEncoding(json_file_path:str)->BatchEncoding:
    return BatchEncoding(json.load(  open(json_file_path, 'r', encoding='utf-8')  ))
        
def batch_iterator(dataset, batch_size):
    print("batch iterator ...")
    for i in range(0, len(dataset), batch_size):
        yield dataset[i : i + batch_size]["text"]

def batch_iterator_w_tqdm(dataset, batch_size):
    print("batch iterator ...")
    for i in tqdm(range(0, len(dataset), batch_size), desc="parsing data"):
        yield dataset[i : i + batch_size]["text"]
        
def iterable_dataset_batch_iterator(dataset, batch_size):
    batch = []
    for row in dataset:
        batch.append(row)
        if len(batch) == batch_size:
            yield batch
            batch = []
    if batch:  # Yield the remaining elements in the last batch
        yield batch



        
        
def batch_files_iterator(file_list:list, batch_size):
    for file_path in tqdm(file_list, total=len(file_list), desc="batch_files_iterator"):
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = []
            for line in f:
                lines.append(line.strip())
                if len(lines) == batch_size:
                    yield lines
                    lines = []
            # Yield any remaining lines in the file
            if lines:
                yield lines
                
def batchIterator(dataset, batch_size=1000):
    print("batch iterator ...")
    #for i in tqdm(range(0, len(dataset), batch_size), desc="parsing data"):
    for i in range(0, len(dataset), batch_size):
        yield dataset[i : i + batch_size]["text"]
        
        

def combine_iterable_datasets(datasets:list[IterableDataset],max_records:int,percentage_of:float=.001)->IterableDataset:
    _:list[Dataset] = []
    total_records = 0
    for dataset in datasets:
        _max = dataset.dataset_size
        if _max > max_records:
            _max = int(_max * percentage_of)
        _.append(dataset.take(_max))
        total_records+=_max

    return interleave_datasets(_), total_records

def get_ultrachat_dataset(offset:int, max_to_fetch:int)->list[tuple]:
    resultset:list[tuple] = []
    for dataset in load_dataset(**data_targets["openbmb"]).skip(offset).take(max_to_fetch):
        entry_id=int(dataset['id'])
        rows = list(filter(lambda row: row is not None, map(lambda row: clean_string(row),dataset['data'])))
        for row in rows:
            resultset.append( (entry_id, int(rows.index(row)), row) )
    return resultset



def get_dataset_size(name:str)->int:
   global _targets
   ds = load_dataset(**_targets[name], split="train", streaming=True)
   size = 0 if ds.dataset_size is None else ds.dataset_size
   size = size if size != 0 else sum(1 for _ in ds)
   return size


def get_dataset_column_names(name:str)->list[str]:
   global _targets
   return load_dataset(**_targets[name], split="train", streaming=True).column_names


def clean_string(string:str)->str:
    _txt = string.encode("ascii", "ignore").decode().strip()
    return None if len(_txt)==0 else _txt

def merge_iterable_datasets(_datasets:list[IterableDataset]) -> IterableDataset:
    print(f"merge_iterable_datasets [{len(_datasets)}]")
    return interleave_datasets(_datasets)

def iterable_dataset_from_directory(dirpath) -> IterableDataset:
    print("creating dataset from directory",dirpath)
    return load_dataset(path="text", data_dir=dirpath, split="train", streaming=True)

def count_iterable_datasets(dataset:IterableDataset)-> int:
    print("counting dataset entries in ", type(dataset))
    return sum(1 for _ in dataset)

class DataSets():

    def __init__(self):
        pass


if __name__ == "__main__":

    os._exit(0)
