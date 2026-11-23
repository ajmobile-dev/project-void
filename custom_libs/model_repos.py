#!/usr/bin/env python
llama_main_repo:list[str]= [
	"meta-llama/Llama-3.1-8B",
	"meta-llama/Llama-3.1-8B-evals",
	"meta-llama/Llama-3.1-8B-Instruct",
	"meta-llama/Llama-3.1-8B-Instruct-evals",
	"meta-llama/Llama-3.2-11B-Vision",
	"meta-llama/Llama-3.2-11B-Vision-Instruct",
	"meta-llama/Llama-3.2-1B",
	"meta-llama/Llama-3.2-1B-evals",
	"meta-llama/Llama-3.2-1B-Instruct",
	"meta-llama/Llama-3.2-1B-Instruct-evals",
	"meta-llama/Llama-3.2-1B-Instruct-QLORA_INT4_EO8",
	"meta-llama/Llama-3.2-1B-Instruct-SpinQuant_INT4_EO8",
	"meta-llama/Llama-3.2-3B",
	"meta-llama/Llama-3.2-3B-evals",
	"meta-llama/Llama-3.2-3B-Instruct",
	"meta-llama/Llama-3.2-3B-Instruct-evals",
	"meta-llama/Llama-3.2-3B-Instruct-QLORA_INT4_EO8",
	"meta-llama/Llama-3.2-3B-Instruct-SpinQuant_INT4_EO8",
	"meta-llama/Llama-Guard-3-11B-Vision",
	"meta-llama/Llama-Guard-3-1B",
	"meta-llama/Llama-Guard-3-1B-INT4",
	"meta-llama/Llama-Guard-3-8B",
	"meta-llama/Llama-Guard-3-8B-INT8",
]

llama_extended_repo:list[str]= [
	"meta-llama/Llama-3.1-405B",
	"meta-llama/Llama-3.1-405B-evals",
	"meta-llama/Llama-3.1-405B-FP8",
	"meta-llama/Llama-3.1-405B-Instruct",
	"meta-llama/Llama-3.1-405B-Instruct-evals",
	"meta-llama/Llama-3.1-405B-Instruct-FP8",
	"meta-llama/Llama-3.1-70B",
	"meta-llama/Llama-3.1-70B-evals",
	"meta-llama/Llama-3.1-70B-Instruct",
	"meta-llama/Llama-3.1-70B-Instruct-evals",
	"meta-llama/Llama-3.2-90B-Vision",
	"meta-llama/Llama-3.2-90B-Vision-Instruct",
	"meta-llama/Llama-3.3-70B-Instruct",
	"meta-llama/Llama-3.3-70B-Instruct-evals",
	"meta-llama/Llama-4-Maverick-17B-128E",
	"meta-llama/Llama-4-Maverick-17B-128E-Instruct",
	"meta-llama/Llama-4-Maverick-17B-128E-Instruct-FP8",
	"meta-llama/Llama-4-Maverick-17B-128E-Instruct-FP8-Original",
	"meta-llama/Llama-4-Maverick-17B-128E-Instruct-Original",
	"meta-llama/Llama-4-Maverick-17B-128E-Original",
	"meta-llama/Llama-4-Scout-17B-16E",
	"meta-llama/Llama-4-Scout-17B-16E-Instruct",
	"meta-llama/Llama-4-Scout-17B-16E-Instruct-Original",
	"meta-llama/Llama-4-Scout-17B-16E-Original",
	"meta-llama/Llama-Guard-4-12B",
	"meta-llama/Llama-Prompt-Guard-2-22M",
	"meta-llama/Llama-Prompt-Guard-2-86M",
	"meta-llama/Prompt-Guard-86M",
]

open_ai_model_ids:list[str] = ["openai-community/gpt2", "openai-community/gpt2-medium", "openai-community/gpt2-large", "openai-community/gpt2-xl"]

gemma_model_ids:list[str] = ["google/recurrentgemma-2b-it"]

bloom_model_ids:list[str] = [
                 "bigscience/bloom-560m"
                ,"bigscience/bloomz-560m"
                ,"bigscience/bloom-1b1"
                ,"bigscience/bloomz-1b1"
                ,"bigscience/bloom-1b7"
                ,"bigscience/bloomz-1b7"

]


def repos()->list[str]: return llama_main_repo + llama_extended_repo + open_ai_model_ids + gemma_model_ids + bloom_model_ids