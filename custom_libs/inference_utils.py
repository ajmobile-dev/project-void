import json
import sys
import time
from xml.etree import ElementTree
from xml.etree.ElementTree import Element
from xml.dom import minidom
from dicttoxml import dicttoxml
from timing_utils import *
from transformers import pipeline
from _shell import *
import io
import ctypes
from _llama_cpp_utils import *


tasks:list=["text-generation","image-text-to-text"]
default_instruction_path = "/python/documents/instruction_template.txt"
datetime_information_template = "/python/documents/datetime_information_template.xml"
default_personality_profile = "/python/documents/personality_profile_emotional.xml"
_system_memory_:list[str] = []

import difflib
import time
import re

class AudioEchoFilter:
    def __init__(self, similarity_threshold=0.8, history_expiry_seconds=10):
        self.threshold = similarity_threshold
        self.expiry_time = history_expiry_seconds
        self.tts_history = []  # Stores tuples of (tts_text, timestamp)

    def register_tts_output(self, text: str):
        """Call this right before or during TTS playback."""
        clean_text = text.lower().strip()
        self.tts_history.append((clean_text, time.time()))  #

    def _clean_expired_history(self):
        """Removes TTS phrases that are too old to be picked up by the mic anymore."""
        now = time.time()
        self.tts_history = [item for item in self.tts_history if now - item[1] < self.expiry_time]  #

    def _normalize_homophones(self, text: str) -> str:
        """Standardizes common alpha-1 variations to close the character-matching gap."""
        normalized = text.lower().strip()
        # Strip trailing punctuation marks that distort string length
        normalized = re.sub(r'[.!?,]', '', normalized)
        # Normalize target name homophones directly
        normalized = normalized.replace("alpha-1", "alpha 1")
        normalized = normalized.replace("alpha one", "alpha 1")
        normalized = normalized.replace("alphan", "alpha 1")
        normalized = normalized.replace("l4-1", "alpha 1")
        return normalized

    def should_discard_stt(self, stt_text: str) -> bool:
        """Call this when you receive a new chunk of real-time text from your STT."""
        self._clean_expired_history()  #

        raw_stt = stt_text.lower().strip()
        if not raw_stt:
            return True  # Ignore empty strings

        # Apply target normalization to the incoming speech string
        clean_stt = self._normalize_homophones(raw_stt)

        for tts_text, _ in self.tts_history:  #
            # Apply target normalization to the historical system output
            clean_tts = self._normalize_homophones(tts_text)

            # Calculate the corrected similarity ratio
            similarity = difflib.SequenceMatcher(None, clean_stt, clean_tts).ratio()  #

            if similarity >= self.threshold:
                print(f"[FILTERED] Blocked echo (Similarity: {similarity:.2f}): '{stt_text}'")  #
                return True

        return False  #


chat:list[dict] = []
vision:list[dict] = []
def add_vision_entry(e:dict)->dict:
    global chat
    entry:dict={}
    entry.setdefault("timestamp",get_llm_readable_timestamp_cleaned())
    entry.setdefault("visual_observation",e.get("content").strip())
    vision.append(entry)
    return entry



def new_entry(text:str)->dict:
    return {"role":"assistant" ,"content": text}



def add_chat_entry(name:str, e)->dict:
    global chat

    e = new_entry(e) if isinstance(e,str) else e

    entry:dict={}
    entry.setdefault("name",name)
    entry.setdefault("role",e.get("role"))
    entry.setdefault("timestamp",get_llm_readable_timestamp_cleaned())
    _content = e.get("content")
    entry.setdefault("content",_content.strip() if isinstance(_content,str) else _content)
    chat.append(entry)
    return entry



def pyroClient(uri:str): return Pyro5.api.Proxy(uri)

def inference_pyro_model(pyro_url:str, messages:list[dict],  max_tokens:int=25, temperature:float=0.1)-> str:
    with Pyro5.api.Proxy(pyro_url) as _model_:
        return _model_.inference(messages=messages, max_tokens=max_tokens, temperature=temperature)

class xmldoc():
    def __init__(self,name:str):
        self.name = name
        # 1. Create the root element
        self.root = ElementTree.Element(self.name)

    def add_node(self,e:ElementTree.Element): self.root.append(e)

    def create_new_child_node(self,name:str,text:str=None,attributes:dict=None)->ElementTree.Element:
        # 2. Create a child element (product 1)
        node: ElementTree.Element = ElementTree.SubElement(self.root, name)
        if attributes:
            for key,value in attributes.items():
                node.set(key,value)  # Add an attribute
        if text: node.text = text
        return node

    def toString(self,space:str="\t")->str:
        ElementTree.indent(self.root, space=space)
        xml_bytes = ElementTree.tostring(self.root, encoding="utf-8", xml_declaration=True)
        return str(xml_bytes.decode("utf-8"))



class llm_session_payload(xmldoc):
    def __init__(self):
        super().__init__("llmsession")

        personality_profile = open(default_personality_profile,"r").read().strip()
        personality_profile = ElementTree.fromstring(personality_profile)
        self.add_node(personality_profile)


        time_instructions = open(datetime_information_template, "r").read().strip()
        time_instructions = self.inject_time_values(time_instructions)
        time_instructions = ElementTree.fromstring(time_instructions)
        self.add_node(time_instructions)


        self.instructions = self.create_new_child_node("INSTRUCTIONS")

        self.context = self.create_new_child_node("CONTEXT")
        self.context.text="no_context_provided"


        #self.zeroshot_classifier = pipeline("zero-shot-classification", model="facebook/bart-large-mnli")



    def get_statement_type(self,statement: str) -> str: return self.zeroshot_classifier(statement, self.statement_types)['labels'][0]

    def _now(self) -> str:
        # 1. Get current time in nanoseconds
        nanoseconds = time.time_ns()
        # 2. Convert nanoseconds to seconds for datetime (fractional seconds retain microsecond precision)
        seconds = nanoseconds / 1e9
        dt = datetime.fromtimestamp(seconds)
        # 3. Format to ISO 8601 String
        return dt.strftime(" %Y-%m-%dT%-I:%M:%S %p")

    def add_core_instruction(self,instruction:str):
        new_instruction =  ElementTree.Element("INSTRUCTION")
        new_instruction.text = instruction
        self.instructions.append(new_instruction)



    def inject_time_values(self, content:str)-> str:
        hour, minutes, seconds, milliseconds, amPm, zone = split_time()
        content = content.replace("@_month", current_month())
        content = content.replace("@_day", current_day())
        content = content.replace("@_date", current_date())
        content = content.replace("@_year", current_year())
        content = content.replace("@_time", current_time())
        content = content.replace("@_hour", hour)
        content = content.replace("@_minute", minutes)
        content = content.replace("@_seconds", seconds)
        content = content.replace("@_milliseconds", milliseconds)
        content = content.replace("@_ampm",amPm)
        content = content.replace("@_zone",zone)
        #content = content.replace("@_weather", get_weather_forecast())
        #print(content)
        return content


def system_instruction(instructions)->list[dict]:
    instructions = (
        json.dumps(instructions, indent=2)
        if isinstance(instructions, dict)
        else instructions
    )
    return [
        {"role":"developer", "content": instructions }
    ]

def user_message(prompt)->dict:
    return {"role":"user", "content": prompt}

def basic_message(instructions, prompt)->list[dict]:
    return [
        {"role":"developer", "content": instructions}
        ,{"role":"user", "content": prompt}
    ]

def llm_session_payload_message(prompt,payload:llm_session_payload)->list[dict]:
    return [
        {"role":"system", "content": payload.toString()}
        ,{"role":"user", "content":  prompt}
    ]



def tensor_to_wav_bytes(torch_audio_tensor, sample_rate: int) -> bytes:
    """
    Converts a PyTorch audio tensor to WAV bytes.
    Expects audio_tensor shape: (channels, time) or (1, time)
    """
    # Create an in-memory binary stream
    buffer = io.BytesIO()

    # Save the tensor to the buffer, specifying the format
    import torchaudio
    torchaudio.save(buffer, torch_audio_tensor, sample_rate, format="wav")

    # Retrieve the raw bytes
    wav_bytes = buffer.getvalue()
    return wav_bytes

def query_image(img_uri_path:str,prompt:str):
    return [{ "role": "user", "content": [{"type": "image", "url": img_uri_path }, {"type": "text","text": prompt }] }]


def autocorrect_voice_sample_name_message(user_input):
    global correct_names
    return [
{
        "role": "system",
        "content": [
            {"type": "text",
             "text": "Match the name the user gives you and output the name from this list that it sounds the most like. if no match found output eve."},
            {"type": "text", "text": correct_names}
        ],
    },
    {
        "role": "user",
        "content": user_input
    }
]



def set_running_model(model):
    global _running_model
    _running_model = model
    return _running_model







def store_in_system_memory(entry:str):
    global _system_memory_
    _system_memory_.append(entry)


def unfiltered_instruction(question: str, name: str, max_new_tokens: int = 125, _context="",
                                       _additional_information: str = ""):
    system_instruction_content = open("/python/documents/unfiltered_v1.xml", "r").read()


    timestamp_ms:str = str(time.time_ns() // 1_000_000)

    system_instruction_content = system_instruction_content \
    .replace("@_unix_timestamp_in_milliseconds",timestamp_ms) \
    .replace("@_name",name) \
    .replace("@_max_new_tokens", str(max_new_tokens)) #\
    return [
        {"role": "system", "content": system_instruction_content},
        {"role": "user", "content": question + _context},
    ]


conversation_history:list[str]=[]
def create_xmlcore_instruction_message(question: str, name:str, max_new_tokens:int=75,_context="", _additional_information:str=""):

     system_instruction_content = open("/python/documents/instruction_templatev2.xml", "r").read()
     _system_memory_.append(_context)
     _system_memory: str = ("\n".join(_system_memory_))

     hour,minutes,seconds,milliseconds,amPm,zone = split_time()
     timestamp_ms:str = str(time.time_ns() // 1_000_000)
     system_instruction_content = system_instruction_content \
    .replace("@_unix_timestamp_in_milliseconds",timestamp_ms) \
    .replace("@_name",name) \
    .replace("@_max_new_tokens", str(max_new_tokens)) #\
    #.replace("@_month", current_month()) \
    #.replace("@_day", current_day()) \
    #.replace("@_date", current_date()) \
    #.replace("@_year", current_year()) \
    #.replace("@_time", current_time()) \
    #.replace("@_hour", hour) \
    #.replace("@_minute", minutes) \
    #.replace("@_seconds", seconds) \
    #.replace("@_milliseconds", milliseconds) \
    #.replace("@_ampm",amPm) \
    #.replace("@_zone",zone) \
    #.replace("@_context", _context) \
    #.replace("@_additional_information", _additional_information) \
    #.replace("@_conversation_history", _system_memory)

    # .replace("@_weather", get_weather_forecast())
     print(system_instruction_content)

     return [
        {"role": "system", "content": system_instruction_content},
        {"role": "user", "content": question+_context},
     ]


def create_core_instruction_message(question: str, name: str, max_new_tokens: int = 75, _context="",
                                    _additional_information: str = ""):
    global _system_memory_
    system_instruction_content = open(default_instruction_path, "r").read()
    _system_memory_.append(_context)
    _system_memory: str = ("\n".join(_system_memory_))
    hour, minutes, seconds, milliseconds, amPm, zone = split_time()
    system_instruction_content = system_instruction_content \
        .replace("@_name", name) \
        .replace("@_max_new_tokens", str(max_new_tokens)) \
        .replace("@_month", current_month()) \
        .replace("@_day", current_day()) \
        .replace("@_date", current_date()) \
        .replace("@_year", current_year()) \
        .replace("@_time", current_time()) \
        .replace("@_hour", hour) \
        .replace("@_minute", minutes) \
        .replace("@_seconds", seconds) \
        .replace("@_milliseconds", milliseconds) \
        .replace("@_ampm", amPm) \
        .replace("@_zone", zone) \
        .replace("@_context", _context) \
        .replace("@_additional_information", _additional_information) \
        .replace("@_conversation_history", _system_memory)

    # .replace("@_weather", get_weather_forecast())
    # print(system_instruction_content)

    return [
        {"role": "system", "content": system_instruction_content},
        {"role": "user", "content": question + _context},
    ]




def createMessage(question: str, max_new_tokens:int=75, instruction_path:str=default_instruction_path, _context="", _additional_information:str= ""):
    #print(instruction_path)
    system_instruction_content = open(instruction_path, "r").read()
    #print(system_instruction_content)
    if ( instruction_path == default_instruction_path):
        global _system_memory_
        _system_memory_.append(_context)
        _system_memory: str = ("\n".join(_system_memory_))
        hour,minutes,seconds,milliseconds,amPm,zone = split_time()
        system_instruction_content = system_instruction_content \
            .replace("@_name", "gideon") \
            .replace("@_max_new_tokens", str(max_new_tokens)) \
            .replace("@_month", current_month()) \
            .replace("@_day", current_day()) \
            .replace("@_date", current_date()) \
            .replace("@_year", current_year()) \
            .replace("@_time", current_time()) \
            .replace("@_hour", hour) \
            .replace("@_minute", minutes) \
            .replace("@_seconds", seconds) \
            .replace("@_milliseconds", milliseconds) \
            .replace("@_ampm",amPm) \
            .replace("@_zone",zone) \
            .replace("@_context", _context) \
            .replace("@_additional_information", _additional_information) \
            .replace("@_conversation_history", _system_memory)

    # .replace("@_weather", get_weather_forecast())
    #print(system_instruction_content)

    return [
        {"role": "system", "content": system_instruction_content},
        {"role": "user", "content": question+_context},
    ]






#print(colorama.Style.BRIGHT + colorama.Fore.BLUE + f"imported {basename(__file__,True)}")