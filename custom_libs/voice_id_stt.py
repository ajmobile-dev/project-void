#!/usr/bin/env python

import webrtcvad
import wave
import torch
import time
import threading
import sys
import numpy
import librosa
from transformers.modeling_utils import SpecificPreTrainedModelType
from transformers import Wav2Vec2FeatureExtractor, WavLMForXVector, AutoFeatureExtractor
from transformers.feature_extraction_utils import SpecificFeatureExtractorType
from torch import Tensor
from string_utils import *
from _shell import *
from realtimestt_params import basic_params
from RealtimeSTT import AudioToTextRecorder
from  _audio import play_audio_soundcard


exit_commands:set = set(list(["exit","goodbye","terminate","poweroff","quit"]))

max_duration=1
current_speaker:str="unidentified_user"
_audio_buffer:bytearray = bytearray()
_frame_rate:int=16_000
model_id = "microsoft/wavlm-base-sv"



def get16kHz_wavlm_embedding(pcm_bytes: bytearray) -> torch.Tensor:
    # 1. Convert 16-bit PCM bytearray to int16 NumPy array
    audio_int16 = numpy.frombuffer(pcm_bytes, dtype=numpy.int16)
    # 2. Normalize int16 integers to float32 between [-1.0, 1.0]
    audio_float32 = audio_int16.astype(numpy.float32) / 32768.0
    # 4. Extract features (returns PyTorch tensors)
    inputs = feature_extractor(audio_float32,sampling_rate=16000,return_tensors="pt")
    # 5. Extract the embeddings (X-Vectors)
    with torch.no_grad(): embeddings = model(**inputs).embeddings
    # 6. Normalize the embedding vector to unit length
    embeddings = torch.nn.functional.normalize(embeddings, dim=-1).squeeze()
    return embeddings



def numpy2VoiceFormatTensor16k(audio_numpy:numpy.ndarray,orinal_sample_rate:int):
    import librosa
    audio_tensor = numpy2torchTensor(audio_numpy).numpy()
    return librosa.resample(audio_tensor, orig_sr=orinal_sample_rate, target_sr=16000)


def numpy2torchTensor(audio_numpy:numpy.ndarray)->torch.Tensor:
    # 3. Convert to float32 and normalize to [-1.0, 1.0]
    return (torch.from_numpy(audio_numpy).to(torch.float32) / 32768.0)

def get_embedding_from_numpy_ndarray(audio_numpy:numpy.ndarray, original_sample_rate:int)-> Tensor:
    voice_audio  = numpy2VoiceFormatTensor16k(audio_numpy, original_sample_rate)

    # 3. Extract features into the correct dictionary schema
    _input = feature_extractor(voice_audio, sampling_rate=feature_extractor.sampling_rate, return_tensors="pt")
    return torch.nn.functional.normalize(model(**_input).embeddings, dim=voice_audio.ndim).cpu()


def get_embedding_from_wav(path:str)-> Tensor:
    voice_audio, _ = librosa.load(path, sr=feature_extractor.sampling_rate)
    # 3. Extract features into the correct dictionary schema
    _input = feature_extractor(voice_audio, sampling_rate=feature_extractor.sampling_rate, return_tensors="pt")
    return torch.nn.functional.normalize(model(**_input).embeddings, dim=voice_audio.ndim).cpu()

def is_match(a:Tensor, b:Tensor,threshold:float = 0.86)->tuple[bool,float]:
    similarity = torch.nn.CosineSimilarity(dim=-1)
    result = similarity(a, b)
    return ((result.item() >= threshold), result.item())


def id_voice(o:Tensor)->tuple[str,float]:
    _name="unidentified_user"
    print("id_voice")
    for name, id in voice_ids.items():
        print(len(o),name)
        match, num = is_match(id, o,.84)
        if match:
            _name=name
            break
    return _name, num



def handle_realtime_update(text):
    print(f"Live Text: {text}")
    # 1. Join the raw buffer frames into a single byte string
    #raw_audio_bytes = b''.join(recorder.frames)

    # 2. Convert to an array if you need to manipulate the audio data
    #audio_array = numpy.frombuffer(raw_audio_bytes, dtype=numpy.int16)

    # Optional: Save the live progress to a file
    #save_wav_file("live_capture.wav", raw_audio_bytes)


def save_wav_file(filename, data):
    with wave.open(filename, 'wb') as wf:
        wf.setnchannels(1)  # RealtimeSTT uses Mono by default
        wf.setsampwidth(2)  # 16-bit depth (2 bytes)
        wf.setframerate(_frame_rate)  # Default RealtimeSTT sample rate
        wf.writeframes(data)


def detection_started(): print("\nvadetection started.\n")
def recording_started(): print("\nvadetection recording started.\n")

def handle_recording_stop():
    if hasattr(recorder, 'audio_buffer') and recorder.audio_buffer:
        audio_data = get_embedding_from_numpy_ndarray(
                audio_numpy=numpy.frombuffer(b''.join(recorder.audio_buffer), dtype=numpy.int16)
                ,original_sample_rate=recorder.sample_rate
        )
        print("ready for voice id verification:",type(audio_data))


def isExit(text)->bool:
    return len(text.strip().lower()) > 0


def notempty(text)->bool:
    return len(text.strip()) > 0

def process_text(user_input):
    global current_speaker
    if notempty(user_input):
        maybe_a_command:str = remove_punctuations(user_input).lower().strip()
        if  maybe_a_command in exit_commands:
            print(maybe_a_command)
            os._exit(0)
        else:
            buffer_len = len(_audio_buffer)
            _duration: float = float(buffer_len / _frame_rate)
            if _duration >= max_duration:
                audio_sample = _audio_buffer.copy()
                _audio_buffer.clear()
                current_speaker=id_voice(get16kHz_wavlm_embedding(audio_sample))
                audio_sample.clear()
                del audio_sample


            print(f"{current_speaker}:\"{user_input}\"")






def is_speech_frequency(audio_bytes: bytearray, sample_rate: int = 16000) -> bool:
    # Convert 16-bit PCM bytearray to a numpy array of floats
    audio_data = numpy.frombuffer(audio_bytes, dtype=numpy.int16).astype(numpy.float32)

    if len(audio_data) == 0:
        return False

    # Perform FFT to get frequencies
    fft_vals = numpy.abs(numpy.fft.rfft(audio_data))
    frequencies = numpy.fft.rfftfreq(len(audio_data), 1 / sample_rate)

    # Define human speech frequencies (300Hz - 3400Hz)
    speech_indices = numpy.where((frequencies >= 300) & (frequencies <= 3400))[0]

    # Compare energy in speech bands vs overall energy
    speech_energy = numpy.sum(fft_vals[speech_indices])
    total_energy = numpy.sum(fft_vals)

    if total_energy == 0:
        return False

    # If more than 40% of the audio energy is in the speech band, it's likely voice
    return (speech_energy / total_energy) > 0.4




def contains_voice(audio_bytes: bytearray, sample_rate: int = 16000, aggressiveness: int = 2) -> bool:
    """
    Determines if a bytearray contains speech.
    Aggressiveness: 0 (least filtering) to 3 (most aggressive at filtering noise)
    """
    vad = webrtcvad.Vad(aggressiveness)

    # Calculate bytes per frame for a 30ms window
    # 16-bit PCM = 2 bytes per sample
    frame_duration_ms = 30
    bytes_per_sample = 2
    samples_per_frame = int(sample_rate * frame_duration_ms / 1000)
    bytes_per_frame = samples_per_frame * bytes_per_sample

    # Process the bytearray in chunks
    offset = 0
    voice_frames = 0
    total_frames = 0

    while offset + bytes_per_frame <= len(audio_bytes):
        chunk = bytes(audio_bytes[offset:offset + bytes_per_frame])

        if vad.is_speech(chunk, sample_rate):
            voice_frames += 1
        total_frames += 1

        offset += bytes_per_frame

    if total_frames == 0:
        return False

    # Return True if more than 50% of the frames contain speech
    return (voice_frames / total_frames) > 0.5




def on_audio_chunk(chunk, max_duration:float):
    global _launched_threads, _frame_rate, _audio_buffer
    if contains_voice(chunk, _frame_rate,aggressiveness=3) and is_speech_frequency(chunk):
        _audio_buffer.extend(chunk)

with supress_messaging():
    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    feature_extractor:SpecificFeatureExtractorType = Wav2Vec2FeatureExtractor.from_pretrained(model_id)
    model:SpecificPreTrainedModelType = WavLMForXVector.from_pretrained(model_id).to(device)
    recorder:AudioToTextRecorder = AudioToTextRecorder(model="tiny.en")
    recorder.spinner = False
    recorder.rt_chunk_size = 1024
    recorder.on_recorded_chunk = lambda chunk: on_audio_chunk(chunk, max_duration=9)
    recorder.realtime_model_type = "tiny.en"
    recorder.enable_realtime_transcription = True
    recorder.realtime_processing_pause = 1
    recorder.realtime_transcription_engine = "whisper_cpp"
    # recorder.min_length_of_recording=5.0
    # recorder.post_speech_silence_duration=.5
    # recorder.on_realtime_transcription_update=handle_realtime_update
    # recorder.realtime_model_type="tiny.en"
    # recorder.on_vad_detect_start=detection_started
    # recorder.on_recording_start=recording_started
    # recorder.on_recording_stop=lambda: print(current_speaker)


id_wav_files:list[str]=listFiles("/python/voice_ids",".wav")

voice_ids:dict[str,Tensor] = {
    basename(w,True):
    get_embedding_from_wav(w)
    for w in id_wav_files
}




'''

def handle_recording_stop(_recorder):
    # recorder.frames contains the raw audio chunks collected for the current utterance
    global voice_ids
    if hasattr(_recorder, 'audio_buffer') and _recorder.audio_buffer:
        audio_data = b''.join(_recorder.audio_buffer)
        # Convert raw PCM bytes to a numpy array (16-bit PCM)
        audio_array = numpy.frombuffer(audio_data, dtype=numpy.int16)
        for _path ,base_clip in voice_ids.items():
            score, predict = compare_audio(audio_array,base_clip)
            print(predict.item(), score, _path)

'''