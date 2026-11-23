#!/usr/bin/env python3
import asyncio
import sys
import numpy as np
import sounddevice as sd
import torch
from pocket_tts import TTSModel
from torch import Tensor
from _shell import basename, listFiles

_default_voices: list[str] = [
    "alba", "anna", "azelma", "bill_boerst", "caro_davy", "charles",
    "cosette", "eponine", "eve", "fantine", "george", "jane", "jean",
    "javert", "marius", "mary", "michael", "paul", "peter_yearsley",
    "stuart_bell", "vera"
]
voice_safetensor_directory = "/python/voice_safetensors"
safetensors_files: list[str] = listFiles(voice_safetensor_directory, ".safetensors")
safetensors: dict[str, str] = {basename(fp, True): fp for fp in safetensors_files}
system_voices: dict[str, dict[str, Tensor]] = {}

# 1. Load the model
print("Loading TTSModel...")
model = TTSModel.load_model()

# Helper to support either method name
_get_voice_state = getattr(model, "get_state_for_audio_prompt", None) or getattr(model, "get_stats_for_audio_prompt")

async def load_voice(default_voice_name_or_path: str):
    if default_voice_name_or_path in _default_voices:
        voice_name = default_voice_name_or_path
        target = default_voice_name_or_path
    else:
        voice_name = basename(default_voice_name_or_path, True)
        target = default_voice_name_or_path

    system_voices.setdefault(voice_name, _get_voice_state(target))
    print(f">> added voice state {voice_name}")

async def preload_voices():
    voices = _default_voices + safetensors_files
    tasks = [load_voice(v) for v in voices]
    await asyncio.gather(*tasks)
    print("<<voices loaded>>")

# Run voice preloading
asyncio.run(preload_voices())


def stream_audio(
    text: str,
    voice: str = "alba",
) -> None:
    sample_rate = getattr(model, "sample_rate", 24000)
    print(f"Model ready. Sample rate: {sample_rate} Hz")

    # 1. Retrieve the preloaded voice state
    if voice in system_voices:
        model_state = system_voices[voice]
    else:
        print(f"Voice '{voice}' not preloaded, extracting state dynamically...")
        model_state = _get_voice_state(voice)

    print(f"Using voice: '{voice}'")
    print("Streaming audio chunks to output device... (Ctrl+C to stop)\n")

    # 2. Open audio stream (blocksize=0 allows variable native chunks without glitching)
    with sd.OutputStream(
        samplerate=sample_rate,
        channels=1,
        dtype="float32",
        blocksize=0,
    ) as stream:
        chunk_idx = 0

        # 3. Stream chunks using model_state and text_to_generate
        for chunk in model.generate_audio_stream(
            model_state=model_state,
            text_to_generate=text,
        ):
            if isinstance(chunk, torch.Tensor):
                chunk = chunk.detach().cpu().numpy()

            chunk = np.asarray(chunk, dtype=np.float32)

            # Ensure mono 1D array
            if chunk.ndim > 1:
                chunk = chunk.squeeze()

            if chunk.size == 0:
                continue

            # Play audio chunk directly
            stream.write(chunk)

            chunk_idx += 1
            print(f"\rPlayed chunk {chunk_idx:03d} | Size: {chunk.shape[0]} samples", end="", flush=True)

    print("\n\nFinished playback.")


if __name__ == "__main__":
    prompt = (
        "Hello! This is native chunk streaming using TTSModel from pocket-tts. "
        "Audio is yielded as it is generated, giving you instant real-time response."
    )

    try:
        stream_audio(prompt, voice="alba")
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        sys.exit(0)