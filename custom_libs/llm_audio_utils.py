#!/usr/bin/env python


import io
import torch
import torchaudio
import wave
import numpy as np
import soundcard as sc

def play_wav_bytes(wav_bytes:bytes):
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        sample_width = wf.getsampwidth()
        num_frames = wf.getnframes()
        raw_data = wf.readframes(num_frames)

    # Determine proper numpy dtype based on bit depth
    dtype_map = {1: np.int8, 2: np.int16, 4: np.int32}
    if sample_width not in dtype_map:
        raise ValueError(f"Unsupported sample width: {sample_width}")

    audio_data = np.frombuffer(raw_data, dtype=dtype_map[sample_width])

    # Reshape to (frames, channels) if stereo/multi-channel
    if channels > 1:
        audio_data = audio_data.reshape(-1, channels)

    # Normalize integer PCM data to float32 between -1.0 and 1.0 (required by SoundCard)
    max_val = float(2 ** (8 * sample_width - 1))
    audio_data = audio_data.astype(np.float32) / max_val

    # 3. Play audio through the default speaker
    default_speaker = sc.default_speaker()
    default_speaker.play(audio_data, samplerate=sample_rate)



def tensor_to_wav_bytes(audio_tensor: torch.Tensor, sample_rate: int) -> bytes:
    """
    Converts a PyTorch audio tensor to WAV bytes.
    Expects audio_tensor shape: (channels, time) or (1, time)
    """
    # Create an in-memory binary stream
    buffer = io.BytesIO()

    # Save the tensor to the buffer, specifying the format
    torchaudio.save(buffer, audio_tensor, sample_rate, format="wav")

    # Retrieve the raw bytes
    wav_bytes = buffer.getvalue()
    return wav_bytes


if "__main__" == __name__:
    # Example usage:
    # 1 second of stereo white noise at 44100Hz
    dummy_tensor = torch.randn(2, 44100)
    audio_bytes = tensor_to_wav_bytes(dummy_tensor, 44100)
    print(f"Generated {len(audio_bytes)} WAV bytes.")
