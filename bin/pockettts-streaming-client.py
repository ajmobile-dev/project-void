#!/usr/bin/env python3
import sys
import base64
import queue
import threading
import numpy as np
import sounddevice as sd
import Pyro5.api


class TTSClient:
    def __init__(self, pyro_uri:str):
        self.pyro_uri = pyro_uri

    def stream_and_play_from_pyro(self,text: str, voice: str, emotion: str = "neutral"):
        sample_rate = 24000
        audio_queue = queue.Queue()
        finished = threading.Event()

        def playback_worker():
            prebuffer = []
            while len(prebuffer) < 2 and not finished.is_set():
                try:
                    chunk = audio_queue.get(timeout=0.05)
                    prebuffer.append(chunk)
                except queue.Empty:
                    continue

            with sd.OutputStream(samplerate=sample_rate, channels=1, dtype='float32', blocksize=1024) as stream_out:
                for chunk in prebuffer:
                    stream_out.write(chunk)

                while not finished.is_set() or not audio_queue.empty():
                    try:
                        chunk = audio_queue.get(timeout=0.1)
                        stream_out.write(chunk)
                    except queue.Empty:
                        continue

        player_thread = threading.Thread(target=playback_worker, daemon=True)
        player_thread.start()

        # Pass voice and emotion across Pyro
        with Pyro5.api.Proxy(self.pyro_uri) as proxy:
            for chunk_bytes in proxy.stream_speech(text, voice):
                if isinstance(chunk_bytes, dict) and "data" in chunk_bytes:
                    chunk_bytes = base64.b64decode(chunk_bytes["data"])

                audio_chunk = np.frombuffer(chunk_bytes, dtype=np.float32)
                audio_queue.put(audio_chunk)

        finished.set()
        player_thread.join()

if __name__ == "__main__":
    from _shell import clear_console
    clear_console()
    if len(sys.argv) < 3:
        print(f"Usage: {sys.argv[0]} <pyro_uri> <text> [voice_name] [emotion]")
        sys.exit(1)

    voice_name = sys.argv[3] if len(sys.argv) > 3 else "cate"
    emotion_name = sys.argv[4] if len(sys.argv) > 4 else "neutral"

    TTSClient(sys.argv[1]).stream_and_play_from_pyro(sys.argv[2], voice_name, emotion_name)