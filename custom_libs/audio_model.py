#!/usr/bin/env python

import logging
logger = logging.getLogger('pocket_tts')
logger.setLevel(level=logging.ERROR)
logging.disable()
import sys

from librosa.effects import pitch_shift
from pocket_tts import TTSModel
import librosa
import numpy as np
import torch


tts_model = TTSModel.load_model()

def shift_pitch(tensor_array, sample_rate:int, _bins_per_octave:int=12, _n_steps:int=0):
    return librosa.effects.pitch_shift(y=tensor_array, sr=sample_rate, bins_per_octave=_bins_per_octave, n_steps=_n_steps)

def add_echo(signal, sample_rate, delay_seconds=0.05, decay=0.5):
    delay_samples = int(delay_seconds * sample_rate)
    echoed_signal = np.zeros(len(signal) + delay_samples)
    echoed_signal[:len(signal)] += signal
    echoed_signal[delay_samples:] += decay * signal
    max_val = np.max(np.abs(echoed_signal))
    if max_val > 1.0: echoed_signal /= max_val
    return echoed_signal

def play(_numpy_array, sample_rate):
    try:
        import sounddevice as sd
        sd.play(_numpy_array, sample_rate)
        sd.wait()
        sd.stop()
        sd._terminate()
        del sd
    except Exception as e: raise e

def generate_audio(voice_state,_speech):
    return tts_model.generate_audio(model_state=voice_state, text_to_generate=_speech).detach().numpy()


def get_voice_state(_voice)->dict: return tts_model.get_state_for_audio_prompt(_voice)