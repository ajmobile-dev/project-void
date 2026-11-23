#!/usr/bin/env python


from _shell import *
from _shell import __init_time


import alsaaudio
import soundcard
import sounddevice

import soundfile
import numpy
import warnings
import wave
import filetype
import noisereduce
import torchaudio
import torch

from torch import Tensor
import scipy.signal
import scipy.ndimage
from librosa.effects import pitch_shift
from pathlib import Path
from pydub import AudioSegment
from scipy.signal import butter, lfilter
from scipy.io.wavfile import write

mic = soundcard.default_microphone()


def process_audio_chunk(data:  numpy.ndarray, duration_secs: float, sample_rate:int)->dict:
    _return:dict={}
    _return.setdefault("audio_data", data)
    _return.setdefault("sample_rate", sample_rate)
    _return.setdefault("seconds",duration_secs)
    _return.setdefault("shape",data.shape)
    _return.setdefault("channels",data.shape[1])
    _return.setdefault("max amplitude",f"{ numpy.max( numpy.abs(data)):.4f}")
    return _return


def stream(duration: float = 5.0, sample_rate: int = 44100, channels: int = 1, _mic=mic)->dict:
    print(f"Using Microphone: {_mic.name}")
    # Calculate the exact number of frames required for 30 seconds
    frames_per_block = int(sample_rate * duration)
    try:
        # 3. Open the continuous recording context manager.
        # Using .recorder() queues subsequent reads to prevent sample loss.
        with _mic.recorder(samplerate=sample_rate, channels=channels) as recorder:
            while True:
                audio_data:numpy.ndarray = recorder.record(numframes=frames_per_block)
                yield process_audio_chunk(audio_data, duration, sample_rate)
    except KeyboardInterrupt:
        print("\nStreaming stopped by user.")


def record_and_save(save_as: str | Path, duration: float = 5.0, sample_rate: int = 44100, channels: int = 1):
    # Calculate total frames to record
    frames_per_block = int(sample_rate * duration)

    # 1. Record the audio
    print("Recording...")
    mic = soundcard.default_microphone()
    with mic.recorder(samplerate=sample_rate, channels=channels) as recorder:
        audio_data: numpy.ndarray = recorder.record(numframes=frames_per_block)
    print("Recording finished.")

    # 2. Save the audio to disk (This was missing entirely)
    # Ensure the parent directories exist if a Path object was passed
    file_path = Path(save_as)
    file_path.parent.mkdir(parents=True, exist_ok=True)

    soundfile.write(file_path, audio_data, sample_rate)
    print(f"Saved to {file_path}")



if __name__ == "__main__": pass
printTotalRuntime(__init_time)