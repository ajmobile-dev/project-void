#!/usr/bin/env python

from file_utils import *
from timing_utils import *
from _shell import *
from _tts_audio import *
from emotts import EmoTTS



emotions:list[str] = ["angry", "disgust", "fear", "happy", "neutral", "sad"]
safetensors_dir:str="/python/safetensors"
safetensors:dict[str,str]= { basename(fp,True):fp for fp in listFiles(safetensors_dir,".safetensors")}
safetensor_names:set[str]= set(safetensors.keys())

tts = EmoTTS( weights="/python/_custom_libs/SouraTTS.pt", meta="/python/_custom_libs/SouraTTS.json")


def speak(text:str, voice:str="alba", emotion:str=emotions[4]):
    global tts
    _tensor, sample_rate = tts.to_speech(voice=voice, text=text, emotion=emotion, intensity=1.0)
    _tensor = pitch_shift(_tensor, sr=tts_model.sample_rate, bins_per_octave=6, n_steps=0)
    #_tensor = add_echo(_tensor,  sample_rate=tts_model.sample_rate)
    play_audio_soundcard(_tensor, sample_rate)

def getaudio_bytearray(text:str, voice:str="alba", emotion:str=emotions[4], pitch:int=0):
    global tts
    _tensor, sample_rate = tts.to_speech(voice=voice, text=text, emotion=emotion, intensity=1.0)
    return sample_rate, pitch_shift(_tensor, sr=tts_model.sample_rate, bins_per_octave=6, n_steps=pitch)


