#!/usr/bin/env python
import re
import sys


from RealtimeSTT import AudioToTextRecorder
from contextlib import contextmanager
from scipy.io.wavfile import read
from file_utils import *
from core_functions import *
from _audio import *
from text2speech import *

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
is_cuda = torch.cuda.is_available()
is_cpu = not is_cuda

clear_console()
yes_sir = "Yes, Sir?"
chime_wav = "/python/generated_sounds/8_stereo_output_14.wav"
sample_rate, sound_bytes = read(chime_wav)

_wake_words: str = "jarvis, computer"
models = ["tiny.en",  "base.en", "small.en", "medium.en", "large.en"]
model = models[2]


@contextmanager
def ignore_stderr_2():
    try:
        yield
    finally:
        pass


@contextmanager
def ignore_stderr():
    # Keep a duplicate of the original stderr
    devnull = os.open(os.devnull, os.O_WRONLY)
    old_stderr = os.dup(sys.stderr.fileno())

    # Redirect stderr to /dev/null
    os.dup2(devnull, sys.stderr.fileno())
    os.close(devnull)

    try:
        yield
    finally:
        # Restore original stderr
        os.dup2(old_stderr, sys.stderr.fileno())
        os.close(old_stderr)


def on_realtime_update(text):
    print(f"\rReal-time: {text}", end="", flush=True)

def my_listener_start():
    pass
    #print("system is online and listening.")
    #print("🎙️ The system is now actively listening for your voice!")

def my_recording_start():
    pass
    #print("🔴 Recording has officially started!")


print("initializing realtimestt engine...")
with ignore_stderr_2():
    recorder = AudioToTextRecorder(
        model="turbo",
        transcription_engine="faster_whisper",
        wake_words=_wake_words,  # Activates recording only AFTER hearing this keyword
        #wake_words_sensitivity=1.0,  # Adjust keyword detection sensitivity
        #wakeword_backend="pvporcupine",  # or
        spinner=True,  # Disable terminal loading spinner
        #device=device,  # Options: "cuda" or "cpu"
        compute_type="int8" if is_cpu else "float16",  # Use "int8" or "float32" if running on CPU
        language="en",  # Hardlock the pipeline to English
        use_microphone=True,
        min_length_of_recording=.8,       # Minimum seconds of audio required
        post_speech_silence_duration=0.2,  # Seconds of silence to end recording
        # input_device_index=None,           # System default microphone
        # enable_realtime_transcription=True, # Continuously stream partials
        # realtime_processing_pause=0.1,     # Latency interval in seconds
        # on_realtime_transcription_update=on_realtime_update,
        # wake_word_timeout=6.0,                 # Wait time for voice after activation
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



def _record() -> str:
    return recorder.text()


def get_user_input() -> str:
    text = _record().lower()
    for kw in _wake_words.split(","):
        text = re.sub(rf"\b{kw.strip()}\b[^\w\s]?", "", text, count=1)
    return text
