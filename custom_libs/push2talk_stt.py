#!/usr/bin/env python

import realtimestt_params
from _shell import *
import torch
import os
from RealtimeSTT.audio_recorder import AudioToTextRecorder
from pynput import keyboard
from pynput.keyboard import KeyCode, Key
import threading
import time
import _audio

terminate_app:bool = False
recording_in_session:bool = False

clear_console()



device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
_params = realtimestt_params.basic_params.copy()
_params["model"]="small.en"
_params["device"]=device
_params["compute_type"]=("float16" if torch.cuda.is_available() else "int8")
_params["spinner"]=False


print("loading model...")
with supress_messaging(): recorder:AudioToTextRecorder = AudioToTextRecorder(**_params)
print("model loaded.")


def _action(action:str,key:KeyCode):
    global recording_in_session, recorder, terminate_app
    if key == keyboard.Key.esc: os._exit(0)
    else:
        if key == keyboard.Key.ctrl_r:
            recording_in_session = not recording_in_session
            _audio.mute(not recording_in_session)
            print(f"{action}: microphone[{ "unmuted" if recording_in_session else "muted" }]")

        return True

def on_press(key): return _action("on_press",key)

def on_release(key): return _action("on_release",key)

def init_threads():
    global keyboard_thread
    # Start the listener and keep it running
    keyboard_thread = keyboard.Listener(suppress=True,on_press=on_press, on_release=on_release)
    recorder.start()
    keyboard_thread.start()
    print("application started.")
    keyboard_thread.join()


def start_listener_service(): return threading.Thread(target=init_threads)

#with keyboard.Listener(suppress=True,on_press=on_press, on_release=on_release) as listener:





'''

#for count in range(10): recorder.text(print)
#recorder.stop()
import sys
import soundcard
import pyaudio
from soundcard.pulseaudio import _Microphone, _SoundCard
input_device_index=-1
input_device_name=None
with supress_messaging():
    p = pyaudio.PyAudio()
    for index in range(p.get_device_count()):
      info = p.get_device_info_by_index(index)
      if info.get('maxInputChannels') > 0 and info.get('name') == "USB PnP Audio Device Mono":
          input_device_index = index
          input_device_name = info.get('name')
          break
    p.terminate()

#_params["input_device_index"]=input_device_index
print(input_device_index, input_device_name)
recorder:AudioToTextRecorder = AudioToTextRecorder(
        model="tiny.en",
        transcription_engine="faster_whisper",
        spinner=True,  # Disable terminal loading spinner
        #device=device,  # Options: "cuda" or "cpu"
        compute_type=compute_type_,  # Use "int8" or "float32" if running on CPU
        language="en",  # Hardlock the pipeline to English
        use_microphone=True,
        min_length_of_recording=.8,       # Minimum seconds of audio required
        #post_speech_silence_duration=0.2,  # Seconds of silence to end recording
        #wake_words=_wake_words,  # Activates recording only AFTER hearing this keyword
        #wake_words_sensitivity=1.0,  # Adjust keyword detection sensitivity
        #wakeword_backend="pvporcupine",  # or
        #input_device_index=None,           # System default microphone
        #enable_realtime_transcription=True, # Continuously stream partials
        #realtime_processing_pause=0.1,     # Latency interval in seconds
        #on_realtime_transcription_update=on_realtime_update,
        #wake_word_timeout=6.0,                 # Wait time for voice after activation
        #on_vad_detect_start=my_listener_start,
        #on_recording_start=my_recording_start,
        #min_gap_between_recordings=3,
        #model="small.en",
        #transcription_engine="faster_whisper",
        # Enables live text updates as you speak
        #enable_realtime_transcription=True,
        # The tiny model used for live guessing
        #realtime_transcription_engine="whisper_cpp",
        #realtime_model_type="tiny.en"
    )
'''