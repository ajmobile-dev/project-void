#!/usr/bin/env python
import argparse, sys
import json
import time
from urllib import response
import Pyro5.api
import torch
from llama_cpp import Llama, ChatCompletionRequestResponseFormat
from pydantic import BaseModel, Field
from _shell import (clear_console,printTotalRuntime)
context_window_size:int=128_000


class structuredResponse(ChatCompletionRequestResponseFormat):
    response_format: ChatCompletionRequestResponseFormat = ChatCompletionRequestResponseFormat()

class jsonResponse(BaseModel):
    statement: str = Field(description="Output for the user to see.")



@Pyro5.api.expose
class gemma_exb_server(Llama):
    def __init__(self, model_path: str, *args, **kwargs):
        super().__init__(model_path=model_path, *args, **kwargs)


    def emo_inference(self ,messages, temperature:float=0.25 ):
        i=time.time()
        response = self.create_chat_completion(
            messages=messages,
            #max_tokens=max_new_tokens,
            temperature=temperature,
            min_p=0.05,
            top_p=0.5,
            top_k=20,
            stop=["\n", "User:"],
            response_format={
                "type": "json_object",
                "schema": jsonResponse.model_json_schema()
            }


        )
        try:
            if len(messages) == 1:
                print(messages[0]["content"])
            else: print(messages[1]["content"])
        except: pass
        printTotalRuntime(i)
        response =  response["choices"][0]["message"]["content"].strip()

        return json.loads(response)


    def inference(self, messages, max_tokens: int = 100, temperature:float=0.25)->str:
        i=time.time()
        response = self.create_chat_completion(
            messages=messages,
            #max_tokens=max_tokens,
            temperature=temperature,
            min_p=0.05,
            top_p=0.5,
            top_k=20,
            stop=["\n", "User:"]

        )
        try:
            if len(messages) == 1:
                print(messages[0]["content"])
            else: print(messages[1]["content"])
        except: pass
        printTotalRuntime(i)
        return response["choices"][0]["message"]["content"].strip()

    def inference_text_prompt(self, prompt:str, max_tokens: int = 100, temperature:float=0.25):
        response = self.create_completion(
            prompt=prompt,
            #max_tokens=max_tokens,
            temperature=temperature
        )

        return response["choices"][0]["text"].strip()


