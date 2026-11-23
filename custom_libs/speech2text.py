#!/usr/bin/env python

from delores_paths import document
from string_utils import *
from realtimestt_params import *
from _shell import *
import torch
from transformers import pipeline


# Define model IDs
# The assistant is the drafter; the 'it' model is the target verifier.

# Initialize the pipeline
# For Gemma 4 multimodal inputs, the 'image-text-to-text' or 'any-to-any' task is preferred.
#zero-shot-classification text-generation


def create_gemma_4_e2b_it_pipeline()->pipeline:
    target_model_id = "google/gemma-4-e2b-it"
    assistant_model_id = "google/gemma-4-e2b-it-assistant"
    return pipeline(
    task="image-text-to-text",
    model=target_model_id,
    assistant_model=assistant_model_id,
    torch_dtype=torch.bfloat16
)


def autocorrect_voice_sample_name_message(user_input):
    names = [basename(o, True) for o in listFiles("/python/voice_samples/")]
    return [
{
        "role": "system",
        "content": [
            {"type": "text",
             "text": "Match the name the user gives you and output the name from this list that it sounds the most like. if no match found output eve."},
            {"type": "text", "text": names}
        ],
    },
    {
        "role": "user",
        "content": user_input
    }
]


def autocorrect_assistant(user_input)->str:
    global pipe
    _i=time.time()
    # 4. Generate the response
    # The pipeline automatically coordinates speculative decoding between target and assistant models
    outputs = pipe(
        text=autocorrect_voice_sample_name_message(user_input),
        max_new_tokens=8,
        return_full_text=False,
        do_sample=True,
        temperature=0.005,
        skip_special_tokens=True
    )
    printTotalRuntime(_i)

    return str(outputs[0]["generated_text"].replace("<turn|>","").strip())






def detection_started(): print("voice activated detection started.")
def recording_started(): print("voice activated recording started.")

def isExit(text)->bool:
    return len(text.strip().lower()) > 0


def notempty(text)->bool:
    return len(text.strip()) > 0

def process(text):
    if notempty(text):
        keyword: str = open(document("keywords.list")).read().lower().strip()
        keword_index:int = find_index_of(keyword,text)
        if keword_index < 0:
            print(f"ignore: {text}")
        elif keword_index > 0:
            print(f"observe: {text}" )
        else:
            text = remove_prefix_keyword(text)
            print(f"acknowledge: {text}" )


def process_text(text):
    if notempty(text):
        if remove_punctuations(text).lower().strip() == "exit":
            print("terminated session.")
            os._exit(0)
        keyword: str = open(document("keywords.list")).read().lower().strip()
        keword_index:int = find_index_of(keyword,text)
        if keword_index < 0:
            print(f"ignore: {text}")
        elif keword_index > 0:
            print(f"observe: {text}" )
        else:
            text = remove_prefix_keyword(text)
            print(f"acknowledge: {text}" )


print(colorama.Style.BRIGHT + colorama.Fore.BLUE + f"imported {basename(__file__,True)}")