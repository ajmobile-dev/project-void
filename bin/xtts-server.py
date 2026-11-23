#!/usr/bin/env python3
import os
import socket
from pathlib import Path
import numpy as np
import torch
import Pyro5.api

os.environ["COQUI_TOS_AGREED"] = "1"
from TTS.api import TTS

# Prosody parameters tailored per emotion
EMOTION_PRESETS = {
    "neutral": {"temperature": 0.72, "speed": 1.00, "top_p": 0.85},
    "happy":   {"temperature": 0.85, "speed": 1.08, "top_p": 0.90},
    "excited": {"temperature": 0.90, "speed": 1.14, "top_p": 0.92},
    "sad":     {"temperature": 0.55, "speed": 0.88, "top_p": 0.75},
    "angry":   {"temperature": 0.90, "speed": 1.16, "top_p": 0.85},
    "calm":    {"temperature": 0.60, "speed": 0.92, "top_p": 0.80},
}

def load_all_voice_profiles(voices_dir: str, device="cuda"):
    profiles = {}
    path_obj = Path(voices_dir)
    if not path_obj.exists():
        print(f"[WARN] Voices directory not found: {voices_dir}")
        return profiles

    for pth_file in path_obj.glob("*.pth"):
        voice_name = pth_file.stem.lower()
        print(f"[TTS] Pre-loading voice profile: {voice_name}")
        profiles[voice_name] = torch.load(pth_file, map_location=device)
    return profiles


@Pyro5.api.expose
class TTSService:
    def __init__(self):
        device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"[TTS] Staging XTTS model onto {device}...")
        tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)
        self.model = tts.synthesizer.tts_model
        self.profiles = load_all_voice_profiles("/python/custom_xtts_v2_voices", device=device)
        print(f"[TTS] Ready with {len(self.profiles)} preloaded voice profiles.")

    def stream_speech(self, text: str, voice_name: str, emotion: str = "neutral"):
        v_name = voice_name.lower()
        emo = emotion.lower()

        # 1. Check if an emotion-specific voice profile exists (e.g. 'cate_happy.pth')
        # Otherwise fall back to the base profile ('cate.pth')
        profile_key = f"{v_name}_{emo}"
        if profile_key in self.profiles:
            profile = self.profiles[profile_key]
        elif v_name in self.profiles:
            profile = self.profiles[v_name]
        else:
            raise KeyError(f"Voice '{v_name}' not found. Available: {list(self.profiles.keys())}")

        gpt_cond = profile["gpt_cond_latents"]
        spk_emb = profile["speaker_embedding"]

        # 2. Get dynamic prosody tuning for the requested emotion
        settings = EMOTION_PRESETS.get(emo, EMOTION_PRESETS["neutral"])

        # 3. Stream generated chunks with applied emotion parameters
        chunks = self.model.inference_stream(
            text=text,
            language="en",
            gpt_cond_latent=gpt_cond,
            speaker_embedding=spk_emb,
            stream_chunk_size=20,
            temperature=settings["temperature"],
            speed=settings["speed"],
            top_p=settings["top_p"]
        )

        for chunk in chunks:
            raw_bytes = chunk.detach().cpu().numpy().astype(np.float32).tobytes()
            yield raw_bytes


if __name__ == "__main__":
    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=5180)
    daemon_uri = str(daemon.register(obj_or_class=TTSService(), objectId="xtts")).lower().replace("0.0.0.0", socket.gethostname())

    print(f"\n[DAEMON READY] {daemon_uri}")
    print(f"Kill command: kill -9 {os.getpid()}\n")
    daemon.requestLoop()