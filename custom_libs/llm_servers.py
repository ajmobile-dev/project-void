#!/usr/bin/env python

from delores_paths import document
import torch
context_window_size:int=128_000

import inference_utils
from inference_utils import *



#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################
# 1. Define a dummy callback function
def silent_log_callback(level, message, user_data): pass
# 2. Convert it to a C-compatible function pointer
log_callback = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)(silent_log_callback)
# 3. Register the callback to replace the standard logger
llama_cpp.llama_log_set(log_callback, ctypes.c_void_p())
#################--DISABLES-LLAMA.CPP.ANNOYING.LOGGING--###################################################################

classify_instructions_path=document("statement_type_classifier.instructions")



@Pyro5.api.expose
class model_server(Llama):
    classifier_instructions: str = open(classify_instructions_path, "r").read().strip()
    class structuredResponse(BaseModel): statement:str = Field(description="Output for the user to see.")

    @staticmethod
    def statement_classifier_instruction(statement:str)->str:
        return model_server.classifier_instructions.replace("@_statement",statement)

    def __init__(self, model_path: str, *args, **kwargs):
        super().__init__(model_path=model_path, *args, **kwargs)


    def shutdown(self): self.close()
    def emo_inference(self ,messages, temperature:float=0.25 ):
        i=time.time()
        response = self.create_chat_completion(
            messages=messages
            ,temperature=temperature
            ,min_p=0.05
            ,top_p=0.5
            ,top_k=20
            ,stop=["\n", "User:"]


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
            max_tokens=max_tokens,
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

    def text_inference(self, text:str, max_tokens: int = 100, temperature:float=0.25):
        response = self.create_completion(
            prompt=text,
            max_tokens=max_tokens,
            temperature=temperature
        )
        return response["choices"][0]["text"].strip()

    def classify_statement(self, statement:str):
        response = self.create_completion(
             prompt=model_server.statement_classifier_instructions(statement)
            ,max_tokens=4
            ,temperature=0.0
            ,echo=False
        )

        text_response = response["choices"][0]["text"].strip()
        return text_response

