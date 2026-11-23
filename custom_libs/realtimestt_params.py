#!/usr/bin/env python
import torch
basic_params:dict = {
    "on_recording_stop":None,
    "spinner":True,
    "transcription_engine":"faster_whisper",
    "model":"tiny.en",
    "compute_type":str("int8" if not torch.cuda.is_available() else "float16"),
    "language":"en",
    "use_microphone":True,
    "min_length_of_recording":0.3,
    "post_speech_silence_duration":0.075
}

params_with_wakeword:dict = {
    "on_recording_stop":None,
    "spinner":False,
    "transcription_engine":"faster_whisper",
    "model":None,
    "device":None,
    "compute_type":None,
    "language":"en",
    "use_microphone":True,
    "min_length_of_recording":1,
    "post_speech_silence_duration":3,
    "wake_words":"computer",
    "wake_words_sensitivity":1.0,
    "wakeword_backend":"pvporcupine"
}


#wake_words=_wake_words,  # Activates recording only AFTER hearing this keyword
#wake_words_sensitivity=1.0,  # Adjust keyword detection sensitivity
#wakeword_backend="pvporcupine",  # or
#input_device_index=None,   # System default microphone
#enable_realtime_transcription=True, # Continuously stream partials
#realtime_processing_pause=0.1,     # Latency interval in seconds
#on_realtime_transcription_update=on_realtime_update,
#wake_word_timeout=6.0,         # Wait time for voice after activation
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