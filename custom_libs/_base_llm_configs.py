#!/usr/bin/bash

from _json_llm_configs import *
import os
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
import warnings
warnings.filterwarnings("ignore")
warnings.warn("This is a warning message!") 

from transformers import AutoModelForCausalLM, BloomConfig, LlamaConfig, GPT2Config
from accelerate import init_empty_weights
import torch


base_chat_template = (
        "{% for message in messages %}"
        "<|im_start|>{{ message['role'] }}\n{{ message['content'] }}<|im_end|>\n"
        "{% endfor %}"
        "{% if add_generation_prompt %}"
        "<|im_start|>assistant\n"
        "{% endif %}"
    )





parameter_vocab_guide = { 
							 "26K":range(256,1001)
							,"52K":range(1000,4001)
							,"78K":range(3000,5001)
							,"101K":range(256,1001)
							,"105K":range(3000,5001)
							,"203K":range(32,257)
							,"305K":range(3000,8001)
							,"400K":range(3000,8001)
							,"406K":range(3000,8001)
							,"800K":range(3000,8001)
							,"1M":range(3000,10001)
							,"3M":range(3000,8001)
							,"4M":range(3000,8001)
							,"6M":range(3000,8001)
							,"12M":range(16000,32001)
							,"18M":range(16000,32001)
							,"25M":range(16000,32001)
							,"50M":range(4000,16001)
							,"75M":range(4000,16001)
							,"100M":range(16000,32001)
							,"201M":range(16000,32001)
							,"302M":range(16000,32001)
							,"402M":range(32000,50001)
							,"403M":range(32000,50001)
							,"805M":range(32000,49001)
							,"1B":range(32000,128001)
						}

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")



def getConfigsArguments(index:int=-100)->dict:
	return [ preconfigured_args[index] ] if index > -1 else preconfigured_args

def getConfiguredModel(config):
    with init_empty_weights():
        model = AutoModelForCausalLM.from_config(config=config).to_empty(device=device)
    model.init_weights()
    model.tie_weights()
    return model

def getBloomConfig(args:dict):
    return BloomConfig(**args)

def getLlamaConfig(args:dict):
    return LlamaConfig(**args)

def getGPT2Config(args:dict):
    return GPT2Config(**args)

def buildConfig(hidden_size:int,num_hidden_layers:int,num_attention_heads:int=16,vocab_size:int=0) -> dict:
    return {
                         "max_position_embeddings": 2048
                        ,"model_max_length": 2048
                        ,"hidden_size": hidden_size
                        ,"num_hidden_layers": num_hidden_layers
                        ,"num_attention_heads": num_attention_heads
                        ,"vocab_size": vocab_size
                 }
                 
                 
def getConfigs()->dict:
    configs = []
    range_hidden_sizes = list(map(lambda x: pow(2, x), range(4, 12)))
    range_hidden_layers = list( map( lambda x: (x*8),range(1,5)) )
    for hidden_size in range_hidden_sizes:
        for num_hidden_layers in range_hidden_layers:
            configs.append( buildConfig(hidden_size, num_hidden_layers) )
    return configs
    
    

if __name__ == "__main__": sys.exit(0)
