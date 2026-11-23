#!/usr/bin/env python3
import os
import sys
import time
from pathlib import Path
import numpy as np
import torch
import torchaudio
from _shell import *
# Explicitly ensure system threads don't fight over core math libraries on host CPU
os.environ["OMP_NUM_THREADS"] = "4"
os.environ["MKL_NUM_THREADS"] = "4"
os.environ["COQUI_TOS_AGREED"] = "1"

from TTS.api import TTS

try:
    from _shell import basename
except ImportError:
    basename = lambda path, strip_ext=False: Path(path).stem if strip_ext else Path(path).name

if len(sys.argv) < 2:
    print(f"Usage: {sys.argv[0]} <path_to_audio.wav> [custom_text]", file=sys.stderr)
    sys.exit(1)

src = os.path.abspath(sys.argv[1])
user_text = sys.argv[2] if len(
    sys.argv) > 2 else "This audio is generated incredibly fast because we loaded pre-computed speaker latents."


def main():
    if not os.path.isfile(src):
        print(f"[CRITICAL ERROR] Source audio file not found: {src}", file=sys.stderr)
        sys.exit(1)

    if not torch.cuda.is_available():
        print("[CRITICAL ERROR] PyTorch cannot see your GPU! Check nvidia-smi.", file=sys.stderr)
        sys.exit(1)

    device = "cuda"
    print(f"\n[TTS] Staging XTTS layers directly into VRAM on device: {device}...")
    tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)

    # 1. Extract speaker latents and conditioning
    print(f"[XTTS] Extracting voice embeddings from: {src} ...")
    start_time = time.time()
    gpt_cond_latents, speaker_embedding = tts.synthesizer.tts_model.get_conditioning_latents(audio_path=[src])
    print(f"[SUCCESS] Conditioning extracted in {time.time() - start_time:.2f}s")

    # 2. Save the tensors to .pth disk profile
    voice_profile = {
        "gpt_cond_latents": gpt_cond_latents,
        "speaker_embedding": speaker_embedding
    }

    save_as = f"{Path(src).stem}.pth"
    torch.save(voice_profile, save_as)
    print(f"[SUCCESS] Voice profile exported successfully to {os.path.abspath(save_as)}")

    # Clear memory references to ensure we actually reload cleanly
    del gpt_cond_latents, speaker_embedding

    # 3. Reload the profile from the .pth file (access dict keys properly)
    print(f"[XTTS] Reloading voice profile from disk: {save_as} ...")
    loaded_profile = torch.load(save_as, map_location=device)
    gpt_cond_latents = loaded_profile["gpt_cond_latents"]
    speaker_embedding = loaded_profile["speaker_embedding"]

    # 4. Run low-level accelerated model inference
    for i in range(10):
        print(f"[TTS] Synthesizing speech: \"{user_text}\" ...")
        inf_start = time.time()
        outputs = tts.synthesizer.tts_model.inference(
            text=user_text,
            language="en",
            gpt_cond_latent=gpt_cond_latents,
            speaker_embedding=speaker_embedding
        )
        inf_elapsed = time.time() - inf_start
        print(f"[SUCCESS] Speech synthesized in {inf_elapsed:.2f} seconds!")

    # 5. Save the generated audio to output.wav
    output_wav = "output.wav"
    wav_data = outputs["wav"]

    # XTTS output sample rate is 24000 Hz
    sample_rate = getattr(tts.synthesizer, "output_sample_rate", 24000)

    try:
        # Coqui's built-in saver
        tts.synthesizer.save_wav(wav_data, output_wav)
    except Exception:
        # Fallback to torchaudio
        if isinstance(wav_data, np.ndarray):
            wav_tensor = torch.from_numpy(wav_data).unsqueeze(0)
        elif isinstance(wav_data, torch.Tensor):
            wav_tensor = wav_data.unsqueeze(0) if wav_data.ndim == 1 else wav_data
        else:
            wav_tensor = torch.tensor(wav_data, dtype=torch.float32).unsqueeze(0)
        torchaudio.save(output_wav, wav_tensor.cpu(), sample_rate)

    print(f"[SUCCESS] Master audio saved to: {os.path.abspath(output_wav)}")


if __name__ == "__main__":
    main()