#!/usr/bin/env python
import os
import sys
import queue
import collections
from RealtimeSTT import AudioToTextRecorder

# A thread-safe queue to cache incoming audio chunks dynamically
audio_buffer = collections.deque()


def chunk_callback(chunk: bytes):
    """
    Appends every captured live audio frame into the buffer array.
    """
    audio_buffer.append(chunk)


def main():
    print("Initializing engine...")

    # Bind the recorder chunk collector
    recorder = AudioToTextRecorder(
        on_recorded_chunk=chunk_callback,
        spinner=False
    )

    print("\nListening... Speak into the microphone. (Press Ctrl+C to exit)\n")

    try:
        while True:
            # 1. Clear buffer state right before recording/waiting for the next utterance sentence
            audio_buffer.clear()

            # 2. Block until a complete sentence text block is fully determined
            text_output = recorder.text()

            # 3. Drain the synchronized buffer to capture the matching audio sequence
            complete_utterance_bytes = b"".join(list(audio_buffer))

            # Process the text and its matching raw data sequence
            if text_output.strip():
                print(f"\n[Text]: {text_output.strip()}")
                print(f"[Audio]: Captured {len(complete_utterance_bytes)} complete matching bytes.")

                # Optional: Write the byte stream straight into an offline file asset
                # with open("sentence.pcm", "wb") as f:
                #     f.write(complete_utterance_bytes)

    except KeyboardInterrupt:
        print("\nShutting down pipeline processing gracefully...")
    finally:
        recorder.shutdown()


if __name__ == "__main__":
    main()
