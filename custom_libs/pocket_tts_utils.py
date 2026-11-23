#!/usr/bin/env python
from pocket_tts import TTSModel

print("start:", str(__file__).split("/")[-1].split(".")[0])

import torch
from torch import nn
from _shell import *
import pocket_tts
import sounddevice


__verbose__:bool = False


emotions:list[str] = ["angry", "disgust", "fear", "happy", "neutral", "sad"]
# noinspection SpellCheckingInspection
_default_voices:list[str]=["alba","anna","azelma","bill_boerst","caro_davy","charles","cosette","eponine","eve","fantine","george","jane","jean","javert","marius","mary","michael","paul","peter_yearsley","stuart_bell","vera"]

_DEFAULT_VOICE_=_default_voices[0]

voice_safetensor_directory="/python/voice_safetensors"
safetensors_files:list[str] = listFiles(voice_safetensor_directory, ".safetensors")
safetensors:dict[str,str]= {basename(fp,True):fp for fp in safetensors_files}
system_voices:dict[str, torch.Tensor]= {}




def get_system_voice_list() -> list[str]: return list(system_voices.keys())

def tts_chunk_text(text: str, max_chars: int = 150) -> list[str]:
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


_verbose_:bool = False









class baseTTSModel():
    def __init__(self):
            self.tts_model:TTSModel = baseTTSModel.get_default_model()


    def speak(self,text:str, voice: str, _mute: bool = True, print_text:bool=False): ...
    def speak_emote(self, text: str, voice: str = "alba", emotion: str = "neutral",  _mute: bool = True, print_text:bool=False): ...

    def getaudio_bytearray_data(self, text: str, voice: str) -> tuple[torch.Tensor | list, int, str]:
        try:
            if __verbose__ : print(f"getaudio_bytearray({text},{voice})")
            if voice in list(system_voices.keys()):
                voice_state_ = system_voices[voice]
            else:
                if __verbose__ : print(f"fetching voice state for audio prompt ({voice})")
                voice_state_ = self.tts_model.get_state_for_audio_prompt(voice)
            safe_chunks = tts_chunk_text(text, max_chars=750)
            audio_tensors = []
            for idx, chunk in enumerate(safe_chunks):
                chunk_audio = self.tts_model.generate_audio(voice_state_, chunk)
                audio_tensors.append(chunk_audio)
            _tensor = torch.cat(audio_tensors, dim=0)
        except Exception as e:
            raise e
        return (_tensor,self.tts_model.sample_rate, text)


    @staticmethod
    def get_default_model()->TTSModel:
        with supress_messaging(): return TTSModel.load_model()


    @staticmethod
    def mute(mute_: bool = True, debug_enabled: bool = False) -> None:
        try:
            import alsaaudio
            # Open the default capture mixer ('Capture' usually routes to default mic)
            mixer = alsaaudio.Mixer(control='Capture', cardindex=-1)
            # Set the record/capture mute switch to 0 (Muted)
            # some hardware treats this as a toggle or uses setrec()
            mixer.setrec(0 if mute_ else 1)
            if debug_enabled: print(f"default microphone {"muted" if mute_ else "unmuted"} successfully via alsa.")
        except Exception as e:
            print(f"alsa control error: {e}")
            print("note: try changing control='capture' to control='master' or check audio permissions.")
            raise e


    @staticmethod
    def play_audio(data:tuple[torch.Tensor | list, int], _mute: bool = True):
        with supress_messaging():
            if _mute:
                baseTTSModel.mute(True)
                sounddevice.play(data[0],data[1], blocking=True)
                _return = sounddevice.wait()
                baseTTSModel.mute(False)
                return _return
            else:
                sounddevice.play(data[0], data[1], blocking=False)
                return 0





class pocketTTSModel(baseTTSModel):
    def __init__(self):
        super().__init__()



    def speak(self,text:str, voice: str, _mute: bool = True, print_text:bool=False):
        data:tuple[torch.Tensor | list, int,str] = self.getaudio_bytearray_data(text,voice)
        self.play_audio((data[0],data[1]),_mute)
        if print_text: print_green(text)









class emoTTSModel(baseTTSModel):
    class EmoShiftLayer(nn.Module):
        EMOTIONS = ["angry", "disgust", "fear", "happy", "neutral", "sad"]

        def __init__(self, hidden_size: int = 1024, injection_layer: int = 5):
            super().__init__()
            self.hidden_size = hidden_size
            self.injection_layer = injection_layer
            self.steering_vectors = nn.ParameterDict({
                emotion: nn.Parameter(torch.zeros(hidden_size))
                for emotion in self.EMOTIONS
            })
            self.active_emotion = "neutral"
            self.intensity = 0.0

        def set_emotion(self, emotion: str, intensity: float):
            assert emotion in self.EMOTIONS, f"Choose from: {self.EMOTIONS}"
            assert intensity >= 0.0, "Intensity must be non-negative"
            self.active_emotion = emotion
            self.intensity = intensity

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            if self.active_emotion == "neutral" or self.intensity == 0.0:
                return x
            vec = self.steering_vectors[self.active_emotion]
            return x + self.intensity * vec.unsqueeze(0).unsqueeze(0)

    def __init__(self, weights:Path|str = f"{Path(__file__).parent.resolve()}/SouraTTS.pt", meta:Path|str = f"{Path(__file__).parent.resolve()}/SouraTTS.json" ):
        super().__init__()
        self.device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
        # Load metadata
        meta_path = Path(meta)
        if meta_path.exists():
            with open(meta_path) as f: self.meta = json.load(f)
            if _verbose_: print(f"  Injection layer : {self.meta.get('injection_layer', 5)}")
            if _verbose_: print(f"  Emotions        : {self.meta.get('emotions')}")
            if _verbose_: print(f"  Trained on      : {self.meta.get('training_data')}")
        else:
            self.meta = {}
            if _verbose_: print(f"Warning: no metadata found at {meta}")
        # Load EmoShift vectors
        self.emo_layer = emoTTSModel.EmoShiftLayer(hidden_size=1024, injection_layer=5)
        weights_path = Path(weights)
        if weights_path.exists():
            state = torch.load(weights_path, map_location=self.device)
            self.emo_layer.load_state_dict(state)
            if _verbose_: print(f"Weights loaded: {weights_path} ({weights_path.stat().st_size / 1024:.1f} KB)")
        else: raise FileNotFoundError(f"Weights not found at {weights_path}\nDownload SouraTTS.pt from https://huggingface.co/Sourajit123/SouraTTS")
        self.emo_layer.eval()
        print(basename(str(__file__)), "loading pocket-tts...")
        self.tts_model._GEN_SECONDS_PADDING = 3.0
        self.tts_model._TOKENS_PER_SECOND_ESTIMATE = 16.0
        self.tts_model.eval()
        print(basename(str(__file__)), "pocket-tts ready.")
        self._hook_handle = self.tts_model.flow_lm.transformer.layers[5].register_forward_hook(lambda module, input, output: self.emo_layer(output))
        self._voice_cache = {}
        if _verbose_: print("SouraTTS v1 ready.\n")

    def speak_emote(self, text: str, voice: str = "alba", emotion: str = "neutral", _mute: bool = True, print_text:bool=False):
        self.emo_layer.set_emotion(emotion, float(0.0 if emotion=="neutral" else 1.0))
        data:tuple[torch.Tensor | list, int,str] = self.getaudio_bytearray_data(text,voice)
        self.play_audio((data[0],data[1]),_mute)
        if print_text: print_green(text)


    def available_emotions(self) -> list[str]:
        return list(filter(lambda e: e != "neutral", emoTTSModel.EmoShiftLayer.EMOTIONS))

    def available_voices(self) -> list: return get_system_voice_list()

    def cleanup(self):
        if self._hook_handle is not None:
            self._hook_handle.remove()
            self._hook_handle = None

    def __del__(self):
        self.cleanup()



with supress_messaging(): init_tts_model: pocket_tts.TTSModel = pocket_tts.TTSModel.load_model()

load_count:int=0

async def load_voice(default_voice_name_or_path:str):
    try:
        global load_count
        default_voice_name:str=None
        if default_voice_name_or_path in _default_voices:
            default_voice_name = default_voice_name_or_path
            system_voices.setdefault(default_voice_name,init_tts_model.get_state_for_audio_prompt(default_voice_name))
        else:
            default_voice_name = basename(default_voice_name_or_path,True)
            system_voices.setdefault(default_voice_name,init_tts_model.get_state_for_audio_prompt(default_voice_name_or_path))
            load_count+=1
        if __verbose__ : print(f"added voice [{default_voice_name}]")
    except Exception as e:
        print( in_yellow( f"voice data for [{default_voice_name}] is not present, skipping." ) )





async def preload_voices():
    voices = _default_voices + safetensors_files
    tasks = [load_voice(voice_name_or_path) for voice_name_or_path in voices]
    all_contents = await asyncio.gather(*tasks)
    print(f"<< {load_count} voices loaded >>")


load_time = time.time()
asyncio.run(preload_voices())
del init_tts_model
printTotalRuntime(load_time, "loading primary resources completed in")
print("end:", str(__file__).split("/")[-1].split(".")[0])

