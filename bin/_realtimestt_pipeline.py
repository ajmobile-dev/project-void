#!/usr/bin/env python
from RealtimeSTT import AudioToTextPipeline


def initialize_clean_microphone():
    # Initialize the real-time transcription pipeline with noise-mitigation parameters
    recorder = AudioToTextPipeline(
        # Use Silero VAD to detect actual speech vs ambient noise
        vad_model="silero",
        # Enable aggressive deactivity detection to stop recording when you stop talking
        silero_deactivity_detection=True,
        # Increase the threshold (Default is usually around 0.5).
        # A higher number (e.g., 0.6 to 0.75) requires clearer speech to trigger the mic.
        vad_threshold=0.65,
        # Minimum duration of silence (in seconds) to register that speaking has ended
        min_silence_duration_ms=400,
        # Clean up audio frames before processing
        ensure_speech_at_start=True,
    )

    return recorder


if __name__ == "__main__":
    print("Initializing microphone... Speak into the mic.")
    pipeline = initialize_clean_microphone()

    # Start the real-time listening loop
    while True:
        text = pipeline.transcribe()
        if text:
            print(f"Transcription: {text}")
