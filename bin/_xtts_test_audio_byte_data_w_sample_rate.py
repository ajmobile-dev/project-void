#!/usr/bin/env python
import os
import sys
import time

import torch
from TTS.api import TTS

# 1. Configuration Constants
SPEAKER_REFERENCE_WAV = "/python/voice_samples/ready/cate-blanchett.wav"  # Your 3-10 second voice sample for cloning
OUTPUT_AUDIO_PATH = "generated_speech.wav"
def getTotalRuntime(start, _message=None):
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message:
        message = f"{_message} completed in {int(minutes)} minutes, {int(seconds)} seconds"
    else:
        message = f"{int(minutes)} minutes and {int(seconds)} seconds"
    return message

def main():
    # Detect GPU acceleration for the g5.4xlarge (NVIDIA A10G)
    device = "cuda" if torch.cuda.is_available() else "cpu"


    text_input = "[Oh my god]... I didn't think you'd make it!"


    print("\n[TTS] Loading XTTS v2 model layers into VRAM...")
    # This pulls or loads the transformers architecture directly into PyTorch space
    tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)

    print("[TTS] Generating audio directly to system memory...")

    # 2. Call .tts() instead of .tts_to_file()
    # This executes purely in RAM/VRAM and returns a raw Python float list
    raw_audio_list = tts.tts(text=text_input, speaker_wav=SPEAKER_REFERENCE_WAV, language="en")

    # 3. Convert the output list natively into a NumPy array
    import numpy as np
    audio_numpy = np.array(raw_audio_list, dtype=np.float32)

    # XTTS v2 always outputs a native master sampling rate of 24kHz
    SAMPLE_RATE = 24000

    print(f"[System] Audio array shape: {audio_numpy.shape} | Sample Rate: {SAMPLE_RATE}Hz")

    # 4. Pipe it directly into your local play engine



if __name__ == "__main__":
    main()
