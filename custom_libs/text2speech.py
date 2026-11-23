print("start:", str(__file__).split("/")[-1].split(".")[0])
import logging
import sys
import time

import torch
from torch import Tensor
from pocket_tts import TTSModel, export_model_state as export_model_state
from _shell import *
from _audio import play_audio_soundcard, mute
from emotts import EmoTTS
import colorama







logger = logging.getLogger('pocket_tts')
logger.setLevel(level=logging.ERROR)
logging.disable()

emotions:list[str] = ["angry", "disgust", "fear", "happy", "neutral", "sad"]
_default_voices:list[str]=["alba","anna","azelma","bill_boerst","caro_davy","charles","cosette","eponine","eve","fantine","george","jane","jean","javert","marius","mary","michael","paul","peter_yearsley","stuart_bell","vera"]
#_default_voices = [_default_voices[0]] + _default_voices[3:5]+ _default_voices[8:9] + _default_voices[18:20]


voice_safetensor_directory="/python/voice_safetensors"
safetensors_files:list[str] = listFiles(voice_safetensor_directory, ".safetensors")
safetensors:dict[str,str]= {basename(fp,True):fp for fp in safetensors_files}


_DEFAULT_VOICE_:str="eve"

_VOICE_INDEX:int=0


load_time=time.time()
with supress_messaging():
    tts_model:TTSModel = TTSModel.load_model()#.to(torch.device("cuda" if torch.cuda.is_available() else "cpu:0"))
    emotion_tts_model:EmoTTS = EmoTTS( weights="/python/custom_libs/SouraTTS.pt", meta="/python/custom_libs/SouraTTS.json")

system_voices:dict[str, Tensor]= {}


async def load_voice(default_voice_name_or_path:str):
    default_voice_name:str=None
    if default_voice_name_or_path in _default_voices:
        default_voice_name = default_voice_name_or_path
        system_voices.setdefault(default_voice_name,tts_model.get_state_for_audio_prompt(default_voice_name))
    else:
        default_voice_name = basename(default_voice_name_or_path,True)
        system_voices.setdefault(default_voice_name,tts_model.get_state_for_audio_prompt(default_voice_name_or_path))
    print(f">> added voice state {default_voice_name}")





async def preload_voices():
    voices = _default_voices + safetensors_files
    # 1. Create a list of async coroutines using a loop
    tasks = [load_voice(voice_name_or_path) for voice_name_or_path in voices]
    # 2. Run all tasks concurrently and gather results
    all_contents = await asyncio.gather(*tasks)
    print(f"<<voices loaded>>")

# Run the async loop
asyncio.run(preload_voices())



printTotalRuntime(load_time, "loading primary resources completed in")

def get_emotions()->list[str]: return emotion_tts_model.available_emotions()

def get_system_voice_list()->list[str]: return list(system_voices.keys())

def add_echo(signal, sample_rate, delay_seconds=0.05, decay=0.5):
    if isinstance(signal, torch.Tensor):
        signal = signal.detach().numpy()
    delay_samples = int(delay_seconds * sample_rate)
    echoed_signal = numpy.zeros(len(signal) + delay_samples)
    echoed_signal[:len(signal)] += signal
    echoed_signal[delay_samples:] += decay * signal
    max_val = numpy.max(numpy.abs(echoed_signal))
    if max_val > 1.0: echoed_signal /= max_val
    return echoed_signal

def getaudio_bytearray(text: str, voice:str=_DEFAULT_VOICE_,echo:float=0.0)->tuple[Tensor|list,int,str]:
    print( f"getaudio_bytearray({text})")
    try:

        print( f"system_voices[{voice}] if voice in list(system_voices.keys()) else system_voices[{_DEFAULT_VOICE_}]")
        voice_state_ = system_voices[voice] if voice in list(system_voices.keys()) else system_voices[_DEFAULT_VOICE_]

        print( "processed chunks")

        print( f"safe_chunks = chunk_text({text}, max_chars=750)")
        safe_chunks = chunk_text(text, max_chars=750)


        audio_tensors = []
        print( "for loop ...")
        for idx, chunk in enumerate(safe_chunks):
            chunk_audio = tts_model.generate_audio(voice_state_, chunk)
            audio_tensors.append(chunk_audio)


        print("_tensor = torch.cat(audio_tensors, dim=0)")
        _tensor = torch.cat(audio_tensors, dim=0)

        print(f"tensor = add_echo(_tensor, sample_rate={tts_model.sample_rate}, delay_seconds={echo})")
        #_tensor = add_echo(_tensor, sample_rate=tts_model.sample_rate, delay_seconds=echo)


    except Exception as e: raise e
    return (_tensor,tts_model.sample_rate,text)


def chunk_text(text: str, max_chars: int = 150) -> list[str]:
    text = re.sub(r'\s+', ' ', text).strip()
    raw_sentences = re.split(r'(?<=[.,;!?—\n])\s+', text)
    final_chunks = []
    current_chunk = ""
    for sentence in raw_sentences:
        if not sentence:
            continue
        if len(sentence) > max_chars:
            if current_chunk:
                final_chunks.append(current_chunk.strip())
                current_chunk = ""
            words = sentence.split(' ')
            for word in words:
                if len(current_chunk) + len(word) + 1 > max_chars:
                    if current_chunk:
                        final_chunks.append(current_chunk.strip())
                    current_chunk = word
                else:
                    current_chunk = f"{current_chunk} {word}" if current_chunk else word
        else:
            if len(current_chunk) + len(sentence) + 1 > max_chars:
                final_chunks.append(current_chunk.strip())
                current_chunk = sentence
            else:
                current_chunk = f"{current_chunk} {sentence}" if current_chunk else sentence
    if current_chunk:
        final_chunks.append(current_chunk.strip())
    return [c for c in final_chunks if c]




def speak(text:str, voice:str=_DEFAULT_VOICE_,echo:float=0.0):
    _tensor: numpy.ndarray = tts_model.generate_audio(model_state=system_voices.get(voice),
                                                      text_to_generate=text)
    # SSS.detach().numpy()
    # _tensor: numpy.ndarray = pitch_shift(_tensor, sr=tts_model.sample_rate, bins_per_octave=12, n_steps=0)
    _tensor = add_echo(_tensor, tts_model.sample_rate, echo)
    # _tensor = _tensor.astype(numpy.int16)
    play_audio_soundcard(torch.tensor(_tensor), tts_model.sample_rate,_mute=False)



def _speak(text, voice, echo:float=0.0):
    _tensor: numpy.ndarray = tts_model.generate_audio(model_state=system_voices.get(voice),
                                                      text_to_generate=text)
    #SSS.detach().numpy()
    #_tensor: numpy.ndarray = pitch_shift(_tensor, sr=tts_model.sample_rate, bins_per_octave=12, n_steps=0)
    _tensor = add_echo(_tensor, tts_model.sample_rate, echo)
    # _tensor = _tensor.astype(numpy.int16)
    mute(True)
    play_audio_soundcard(torch.tensor(_tensor),tts_model.sample_rate)
    time.sleep(0.35)
    mute(False)

def synthesize_speech(
        text      : str,
        voice     : str   = _DEFAULT_VOICE_,
        emotion   : str   = "neutral",
        intensity : float = 1.0,
        echo      : float = 0.0,
        mute_microphone:bool = True,
        print_text:bool = False,
):
    data = emotion_tts_model.synthesize(text=text, voice=system_voices.get(voice),emotion=emotion,intensity=intensity,echo=echo)
    # _tensor = _tensor.astype(numpy.int16)
    if mute_microphone : mute(True)
    if print_text: print(voice, in_green(text) )
    play_audio_soundcard(data[0],emotion_tts_model.model.sample_rate)
    if mute_microphone : mute(False)




print("end:", str(__file__).split("/")[-1].split(".")[0])


#def get_audio_state(reference_audio_path:str): return tts_model.get_state_for_audio_prompt(audio_conditioning=reference_audio_path)

#def export(model_state, destination_path:str): return export_model_state(model_state=model_state, dest=destination_path)

