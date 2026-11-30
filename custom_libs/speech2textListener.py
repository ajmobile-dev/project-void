#!/usr/bin/env python3


import collections
import queue
import threading
import contextlib
from typing import Protocol

import numpy as np
import sounddevice as sd
import torch
from pywhispercpp import constants
from pywhispercpp.model import Model


from watchfiles import cli

from _shell import *
import realtimestt_params
from RealtimeSTT.audio_recorder import AudioToTextRecorder

_debug_:bool = 1==1

is_running:bool = False


class AudioData:
    def __init__(self,ndarray,sample_rate,channels,dtype,dominant_frequency_hz):
        self.bytes = ndarray.tobytes()
        self.sample_rate = sample_rate
        self.channels=channels
        self.dtype=dtype
        self.shape = ndarray.shape
        self.dominant_frequency_hz=dominant_frequency_hz


def get_ndarray_audio_data(audio_data: np.ndarray, sample_rate: int) -> AudioData:
    """
    Analyzes a NumPy array containing audio data to determine channels,
    PCM/data type, and dominant frequency.

    Parameters:
    - audio_data (np.ndarray): The input audio array.
    - sample_rate (int): The sampling rate of the audio (e.g., 44100).

    Returns:
    - dict: A dictionary containing the audio attributes.
    """
    if not isinstance(audio_data, np.ndarray):
        raise ValueError("Input data must be a numpy.ndarray")

    # 1. Determine Channel Layout (Mono vs Stereo)
    # Standard formats: 1D array for mono, 2D array (samples, channels) for stereo
    shape = audio_data.shape
    if len(shape) == 1:
        channels = "mono"
        mix_data = audio_data
    elif len(shape) == 2:
        channels = "stereo" if shape[1] == 2 else f"{shape[1]}-channel"
        # Mix down to mono for general frequency detection across channels
        mix_data = np.mean(audio_data, axis=1)
    else:
        raise ValueError("Unsupported array dimensions for audio data")

    # 2. Get the PCM Data Type / Bit Depth
    dtype_str = str(audio_data.dtype)

    # 3. Calculate Dominant Frequency using Fast Fourier Transform (FFT)
    # Perform FFT on real-valued input
    fft_spectrum = np.fft.rfft(mix_data)
    frequencies = np.fft.rfftfreq(len(mix_data), d=1 / sample_rate)

    # Find the peak frequency component (ignoring the DC offset component at index 0)
    peak_index = np.argmax(np.abs(fft_spectrum[1:])) + 1
    dominant_frequency = float(frequencies[peak_index])

    return AudioData( ndarray=audio_data,sample_rate=sample_rate, channels=channels,dtype=dtype_str, dominant_frequency_hz=round(dominant_frequency, 2) )





class TranscriptionEndpoint(Protocol):
    def process(self,user_input:str,audio_data:AudioData):...



class realtimeSTTModel(threading.Thread):
    def __init__(self,client:TranscriptionEndpoint):
        self.client = client
        self.stt_model = AudioToTextRecorder(**realtimestt_params.basic_params.copy()).start()
        self.is_running = True
        super().__init__()

    def run(self):
        if self.is_running:
            while self.is_running:
                self.stt_model.text(self.client.process)


class SentenceIsolatedTranscriber(threading.Thread):


    def __init__(self, model_name: str, endpoint: TranscriptionEndpoint, n_threads: int = 2,
                 silence_duration_sec: float = 3, silence_threshold: float = 0.015, preroll_sec: float = 0.0, on_block=None):
        """
        preroll_sec: sound from just before the first loud block that is kept, so a first word isn't clipped
        on_block: called with every microphone block (float32, 16 kHz) in the audio thread; must return at once
        """

        with silence_annoying_logging():
            # Core Configuration
            self.endpoint:TranscriptionEndpoint = endpoint
            self.sample_rate = 16000
            self.channels = 1
            self.block_duration_sec = 0.1  # Rapid 100ms polling chunks to accurately track speech bounds
            self.block_size = int(self.sample_rate * self.block_duration_sec)
            super().__init__()

            # Silence / Phrase tuning parameters
            self.silence_threshold = silence_threshold  # Energy below this value is treated as quiet air
            self.silence_duration_sec = silence_duration_sec  # Length of pause needed to signify the end of a sentence
            self.min_phrase_duration_sec = 0.4  # Ignores pops, mic bumps, or coughs

            self.model = Model(
                model_name,
                #n_threads=3,
                print_realtime=False,
                print_progress=False
            )
            self.audio_queue = queue.Queue()
            self.is_running = threading.Event()

            # Audio block buffers
            self.speech_buffer = []
            self.preroll_used = 0
            self.silent_chunks_count = 0
            self.silence_limit = max(1, round(self.silence_duration_sec / self.block_duration_sec))
            self.preroll = collections.deque(maxlen=round(preroll_sec / self.block_duration_sec))
            self.on_block = on_block

    def _audio_callback(self, indata, frames, time_info, status):
        block = indata.copy()
        self.audio_queue.put(block)
        if self.on_block is not None:
            try:
                self.on_block(block)
            except Exception as e:      # the microphone goes on whatever listens to it
                print(f"[microphone] WARN {type(e).__name__}: {e}")

    def _process_isolated_phrase(self):
        """Helper to run the standalone audio block through the engine once."""
        if not self.speech_buffer:
            return

        total_duration = len(self.speech_buffer) * self.block_duration_sec
        if total_duration - self.preroll_used * self.block_duration_sec < self.min_phrase_duration_sec:
            self.speech_buffer.clear()
            return

        # Combine speech segment into a uniform single array
        combined_audio = np.concatenate(self.speech_buffer)
        self.speech_buffer.clear()  # Safely flush history to prevent future duplicates

        try:
            # Completely suppress standard output pollution during processing
            with open(os.devnull, 'w') as devnull:
                with contextlib.redirect_stderr(devnull), contextlib.redirect_stdout(devnull):
                    segments = self.model.transcribe(combined_audio)

            # Print only clean output
            user_input = " ".join([seg.text.strip() for seg in segments if seg.text.strip()])
            if user_input and not user_input.startswith("[") and not user_input.startswith("("):



                user_input = re.sub(r"\.\.\.$", ".", user_input)
                _audio_data:AudioData = get_ndarray_audio_data(combined_audio,constants.WHISPER_SAMPLE_RATE)
                def _run(): self.endpoint.process(user_input,_audio_data)

                if _debug_: print("processing",user_input)
                threading.Thread(target=_run).start()
        except Exception as e:
            raise e

    def _transcription_worker(self):
        while self.is_running.is_set():
            try:
                chunk = self.audio_queue.get(timeout=0.2)
            except queue.Empty:
                continue

            flattened = chunk.flatten()

            # Calculate Root Mean Square (RMS) to determine audio volume/energy
            rms = np.sqrt(np.mean(flattened ** 2)) if len(flattened) > 0 else 0

            if rms > self.silence_threshold:
                # Active speech detected
                if not self.speech_buffer:
                    self.preroll_used = len(self.preroll)
                    self.speech_buffer.extend(self.preroll)
                    self.preroll.clear()
                self.speech_buffer.append(flattened)
                self.silent_chunks_count = 0
            else:
                # Ambient silence detected
                if self.speech_buffer:
                    self.speech_buffer.append(flattened)
                    self.silent_chunks_count += 1

                    # Sentence boundary reached due to extended silence
                    if self.silent_chunks_count >= self.silence_limit:
                        self._process_isolated_phrase()
                        self.silent_chunks_count = 0
                else:
                    self.preroll.append(flattened)

            self.audio_queue.task_done()

    def run(self):
        self.is_running.set()
        self.worker_thread = threading.Thread(target=self._transcription_worker, daemon=True)
        self.worker_thread.start()

        try:
            with sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=self.channels,
                    callback=self._audio_callback,
                    blocksize=self.block_size,
                    dtype='float32'
            ):
                while self.is_running.is_set():
                    time.sleep(0.2)
                self.join()
        except KeyboardInterrupt:
            # Flush any remaining audio in the pipeline before quitting
            self._process_isolated_phrase()
        finally:
            self.stop()

    def stop(self):
        if self.is_running.is_set():
            self.is_running.clear()
            self.worker_thread.join(timeout=1.0)




if __name__ == "__main__":


    if False:
        class Object():
            def __init__(self) -> None: pass

            def process(self, text: str):
                print_green(text)


        with silence_annoying_logging():
            try:
                listener = Object()
                streamer = SentenceIsolatedTranscriber(model_name="tiny.en", endpoint=listener )
                streamer.start()
            except Exception as e:
                print(f"Initialization Error: {e}", file=sys.stderr)
                sys.exit(1)
