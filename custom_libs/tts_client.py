#!/usr/bin/env python3
import sys
import re
import base64
import queue
import threading
from typing import Generator

import numpy as np
import sounddevice as sd
import Pyro5.api
from grpc_status import _async


class TTSClient:
    def __init__(self, pyro_uri: str):
        self.pyro_uri = pyro_uri
        self._playback_lock = threading.Lock()

    def play_audio(self, text: str, voice: str, emotion: str = "neutral"):
        sample_rate = 24000
        audio_queue = queue.Queue()
        finished = threading.Event()

        def playback_worker():
            with self._playback_lock:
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

    def stream_audio(
        self,
        texts: Generator[str, None, None],
        voice: str = "alba",
        emotion: str = "neutral",
        _async: bool = False,
    ) -> str:
        sample_rate = 24000
        text_queue: queue.Queue[str | None] = queue.Queue()
        audio_queue: queue.Queue[np.ndarray] = queue.Queue()
        synthesis_finished = threading.Event()
        synthesized_segments: list[str] = []

        # 1. Playback Worker: keeps a single OutputStream open across all clauses
        def playback_worker():
            with self._playback_lock:
                prebuffer = []
                while len(prebuffer) < 2 and not synthesis_finished.is_set():
                    try:
                        chunk = audio_queue.get(timeout=0.05)
                        prebuffer.append(chunk)
                    except queue.Empty:
                        continue

                with sd.OutputStream(samplerate=sample_rate, channels=1, dtype='float32', blocksize=1024) as stream_out:
                    for chunk in prebuffer:
                        stream_out.write(chunk)

                    while not synthesis_finished.is_set() or not audio_queue.empty():
                        try:
                            chunk = audio_queue.get(timeout=0.1)
                            stream_out.write(chunk)
                        except queue.Empty:
                            continue

        # 2. Synthesis Worker: pulls buffered clauses and streams audio via Pyro5
        def synthesis_worker():
            try:
                with Pyro5.api.Proxy(self.pyro_uri) as proxy:
                    while True:
                        clause = text_queue.get()
                        if clause is None:  # Sentinel value reached
                            break

                        for chunk_bytes in proxy.stream_speech(clause, voice):
                            if isinstance(chunk_bytes, dict) and "data" in chunk_bytes:
                                chunk_bytes = base64.b64decode(chunk_bytes["data"])

                            audio_chunk = np.frombuffer(chunk_bytes, dtype=np.float32)
                            if audio_chunk.size > 0:
                                audio_queue.put(audio_chunk)
            finally:
                synthesis_finished.set()

        # When _async=True, use non-daemon threads so background playback isn't
        # abruptly killed if the main thread finishes immediately after returning.
        is_daemon = not _async
        player_thread = threading.Thread(target=playback_worker, daemon=is_daemon)
        synth_thread = threading.Thread(target=synthesis_worker, daemon=is_daemon)
        player_thread.start()
        synth_thread.start()

        # 3. Text Accumulator: coalesces tokens into natural clauses for smooth prosody
        punctuation_split = re.compile(r'([.!?;:\n]+(?:\s+|$)|,\s+)')
        buffer = ""
        first_chunk_sent = False

        for item in texts:
            if not item:
                continue

            if buffer and not buffer[-1].isspace() and not item[0].isspace():
                buffer += " " + item
            else:
                buffer += item

            # Flush complete clauses/sentences immediately
            while True:
                match = punctuation_split.search(buffer)
                if not match:
                    break

                split_idx = match.end()
                candidate = buffer[:split_idx].strip()

                min_words = 2 if not first_chunk_sent else 4
                if len(candidate.split()) >= min_words or "\n" in buffer[:split_idx]:
                    if any(c.isalnum() for c in candidate):
                        text_queue.put(candidate)
                        synthesized_segments.append(candidate)
                        first_chunk_sent = True
                    buffer = buffer[split_idx:]
                else:
                    break

            # Soft fallback for long unpunctuated stretches
            words = buffer.split()
            max_words = 8 if not first_chunk_sent else 18
            if len(words) >= max_words:
                last_space = buffer.rfind(" ")
                if last_space > 0:
                    candidate = buffer[:last_space].strip()
                    if any(c.isalnum() for c in candidate):
                        text_queue.put(candidate)
                        synthesized_segments.append(candidate)
                        first_chunk_sent = True
                    buffer = buffer[last_space + 1:]

        # Flush any remaining text in the buffer
        remainder = buffer.strip()
        if remainder and any(c.isalnum() for c in remainder):
            text_queue.put(remainder)
            synthesized_segments.append(remainder)

        # Signal synthesis worker that no more clauses are coming
        text_queue.put(None)

        # Only block on synthesis and playback completion if _async is False
        if not _async:
            synth_thread.join()
            player_thread.join()

        return " ".join(synthesized_segments)

if __name__ == "__main__":


    p= '''
	CURRENT FUNCTIONALITY:
		Currently, TTSService as a pyro5 service whose sole function is to take text, convert it to speech and stream it immediately to the local speakers.
		SEE: stream_speech(self,text:str,voice:str)

	ADD FUNCTIONALITY:
		Implement a member function in class TTSService < def stream_generator_speech(self,texts:Generator[str, None, None],voice:str)->bool >
		which will wait for the yielded text from texts:Generator[str, None, None] to be converted into speech and streamed immediately to the local speakers
		and return an int value representing the total number of seconds the function took to complete.

	REQUIRED OUTCOME:
		The generated audio must be played as seamlessly as if it were being generated by the stream_speech(self,text:str,voice:str).
		SEE: stream_speech(self,text:str,voice:str) for implementation references or details.	

'''

    def text():
        for e in p.split(' '):
            yield e
    from _shell import clear_console
    clear_console()


    print(TTSClient( "pyro:tts@mobile:5180" ).stream_audio(text(), _async=True))