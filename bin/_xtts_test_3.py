import os
import re
import queue
import threading
import time
import wave

import torch
import numpy as np
import sounddevice as sd
from TTS.api import TTS

# 1. Initialize XTTS v2
# Enforce the license agreement via environment variable if running headlessly
os.environ["COQUI_TOS_AGREED"] = "1"

device = "cuda" if torch.cuda.is_available() else "cpu"
print(f"Loading XTTS v2 on {device}...")

# Load the core multilingual XTTS v2 model
tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)

# 2. Extract Speaker Conditioning Latents
# XTTS requires a reference audio file to clone/target a voice
REFERENCE_WAV = "/python/voice_samples/ready/scarlett.wav"
language_code = "en"

print("Extracting speaker embedding latents...")
gpt_cond, speaker_emb = tts.synthesizer.tts_model.get_conditioning_latents(
    audio_path=[REFERENCE_WAV]
)

# 3. Thread Safe Communication Queues
# Decouple text streaming from model inference, and inference from soundcard output
text_queue = queue.Queue()
audio_queue = queue.Queue(maxsize=10)  # Maxsize prevents infinite RAM pooling if inference outpaces audio


def audio_playback_worker():
    """Worker thread that pulls audio arrays from the queue and plays them smoothly."""
    # XTTS v2 natively outputs audio at a 24kHz sample rate
    with sd.OutputStream(samplerate=24000, channels=1, dtype="float32") as stream:
        while True:
            chunk = audio_queue.get()
            if chunk is None:  # Sentinel value to exit the loop
                break
            stream.write(chunk)
            audio_queue.task_done()


def xtts_inference_worker():
    """
    Worker thread that pulls clean sentences from the text_queue,
    runs XTTS inference, and streams raw audio chunks into the playback queue
    with structural silence padding to prevent ALSA boundary underruns.
    """
    while True:
        text_chunk = text_queue.get()
        if text_chunk is None:  # Sentinel value to exit the loop
            break

        print(f"[XTTS Processing]: {text_chunk}")
        try:
            # Fetch the inner autoregressive audio stream from XTTS
            chunks = tts.synthesizer.tts_model.inference_stream(
                text=text_chunk,
                language=language_code,
                gpt_cond_latent=gpt_cond,
                speaker_embedding=speaker_emb,
                stream_chunk_size=40
            )

            # Push raw tensor chunks directly to the audio queue
            for audio_tensor in chunks:
                audio_array = audio_tensor.cpu().numpy().astype(np.float32)
                audio_queue.put(audio_array)

            # --- FIX: APARTMENT SILENCE PADDING ---
            # 24,000 samples/sec * 0.15 seconds = 3,600 samples of absolute silence
            # This pads sentence transitions so the sound card never starves or clips tails.
            silence_padding = np.zeros(3600, dtype=np.float32)
            audio_queue.put(silence_padding)

        except Exception as e:
            print(f"Error during XTTS generation: {e}")

        text_queue.task_done()


# Spin up the parallelized worker threads
playback_thread = threading.Thread(target=audio_playback_worker, daemon=True)
inference_thread = threading.Thread(target=xtts_inference_worker, daemon=True)

playback_thread.start()
inference_thread.start()


def stream_text_to_pipeline(text_generator):
    """
    Accepts an individual token stream (e.g., from Gemma 4), buffers via
    sentence triggers, and passes optimized context blocks to the inference queue.
    """
    sentence_buffer = ""
    # Look strictly for natural end-of-sentence boundaries (., !, ?, or newlines)
    # Excludes intermediate commas to prevent micro-chunk text fragmentation
    punctuation_regex = re.compile(r'([.!?\n])')

    print("\n--- Starting Stream Pipeline ---")
    for token in text_generator:
        sentence_buffer += token

        # Check if our current buffer has hit a boundary trigger
        if punctuation_regex.search(sentence_buffer):
            # Split off the complete sentence
            parts = punctuation_regex.split(sentence_buffer)
            # Reconstruct sentence text up to the terminal punctuation mark
            runable_text = "".join(parts[:-1]).strip()
            # Retain the leftover incomplete fragment for the next iteration
            sentence_buffer = parts[-1]

            # Require a minimal semantic character weight (e.g., length > 5)
            # to protect against stray symbols or lone numbers ruining prosody
            if len(runable_text) > 5:
                text_queue.put(runable_text)

    # Process any lingering text trailing at the end of the text generator stream
    if sentence_buffer.strip():
        text_queue.put(sentence_buffer.strip())


# ==========================================
# Simulated Example Context
# ==========================================
def mock_gemma_4_stream():
    """Simulates token delivery coming out of Gemma-4-12B."""
    response = (
        "Hello! I am Gemma four, a highly specialized open weights model. "
        "By setting up this buffering framework, you can stream my tokens directly "
        "into XTTS v2, which produces natural prosody. It effectively manages "
        "the trade-off between latency and intonation, ensuring your voice bot feels responsive."
    )
    for word in response.split(" "):
        yield word + " "
        time.sleep(0.06)  # Mimics local token generation speed


# Run the system pipeline
stream_text_to_pipeline(mock_gemma_4_stream())

# Graceful cleanup orchestration
text_queue.join()  # Wait for all buffered text to process
text_queue.put(None)  # Signal XTTS worker to exit
inference_thread.join()  # Wait for XTTS worker thread to finish remaining chunks

audio_queue.join()  # Wait for soundcard to finish playback of all frames
audio_queue.put(None)  # Signal audio playback worker to exit
playback_thread.join()  # Wait for soundcard thread to terminate gracefully

print("\nStream completely finished.")


def audio_playback_save(output_filename="output.wav"):
    """Worker thread that pulls audio arrays from the queue and writes them smoothly to a WAV file."""
    # Open a WAV file for writing: 1 channel (mono), 2 bytes per sample (16-bit PCM), 24kHz
    with wave.open(output_filename, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)  # 2 bytes = 16-bit
        wav_file.setframerate(24000)

        while True:
            chunk = audio_queue.get()
            if chunk is None:  # Sentinel value to exit the loop
                break

            # Ensure the chunk is a numpy array
            audio_data = np.asarray(chunk)

            # Clip values to prevent distortion if they exceed standard float bounds [-1.0, 1.0]
            audio_data = np.clip(audio_data, -1.0, 1.0)

            # Convert float32 [-1.0, 1.0] to 16-bit signed integers [-32768, 32767]
            pcm_data = (audio_data * 32767).astype(np.int16)

            # Write the raw PCM bytes directly to the file
            wav_file.writeframes(pcm_data.tobytes())

            audio_queue.task_done()

