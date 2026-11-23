#!/usr/bin/env python
import huggingface_hub
import sys

# Initialize client with a specific model
"meta-llama/Llama-3.2-3B-Instruct"
client = huggingface_hub.InferenceClient("gpt2-medium")


def byContext(question, context=[]):
    return  [
    {"role": "system", "content": "Follow the instructions. If you don't know the answer, say \"I dont' know.\""},
    {"role": "system", "content": f"Context: {context}"},
    {"role": "user", "content": f"{question}"},
]



def _exit_requested(_prompt):
    _exit = {"exit", "quit", "terminate", "abort", "stop", "goodbye"}
    _exit = _prompt in _exit
    return _exit



try: _max_tokens=int(sys.argv[1])
except Exception as e: _max_tokens=50

def _complete(_prompt, _max_tokens=_max_tokens):
    #[{ "role": "user", "content": _prompt }]
    response = client.chat_completion(_prompt, max_tokens=_max_tokens)
    return response.choices[0].message.content


convo=[]
response=""
while True:
    prompt = input("=>")
    if _exit_requested(prompt): break
    else:
        convo.append("user:'"+prompt+"'")
        prompt = byContext(prompt,convo)
        response = _complete(prompt)
        print(response)
        convo.append("system:'"+response+"'")


sys.exit(0)