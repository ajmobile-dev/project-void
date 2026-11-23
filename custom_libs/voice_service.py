#!/usr/bin/env python

from _shell import *
import numpy
import soundfile
import torch
from pyannote.audio import Model, Inference
from scipy.spatial.distance import cosine
from transformers import Wav2Vec2FeatureExtractor, WavLMForXVector
from transformers.feature_extraction_utils import SpecificFeatureExtractorType
from transformers.modeling_utils import SpecificPreTrainedModelType


class VoiceService():
    def __init__(self):
        self.device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
        self.inference = Inference(Model.from_pretrained("pyannote/embedding"), window="whole")
        self.voice_id_wavs =  listFiles("/python/voice_ids","wav")
        self.voice_ids:dict[str,numpy.ndarray]={
            basename(f,True):self.getEmbedding(f)
            for f in self.voice_id_wavs
        }


    def getEmbedding(self,wav_file_path:str)->numpy.ndarray: return self.inference(wav_file_path).flatten()


    def find_id_for(self,o: numpy.ndarray) -> dict[str, float]:
        from operator import itemgetter
        results: list[dict] = []
        for name, data in  self.voice_ids.items():
            results.append({"id": name, "similarity":  self.getSimilarity(data, o)})
        return sorted(results, key=itemgetter("similarity"), reverse=True)[0]

    def isSimilar(self, e1:numpy.ndarray, e2:numpy.ndarray, threshhold:float=.75)->tuple[bool,float]:
        result:float =  self.getSimilarity(e1,e2)
        return bool(result >= threshhold) ,result

    def getSimilarity(self, e1:numpy.ndarray, e2:numpy.ndarray)->float:
        _similarity = float(self.compare(e1,e2))
        print("similarity:",_similarity,"rounded:",round(round(1-round(_similarity,1),1),1))
        return round(round(1-round(_similarity,1),1),1)


    def compare(self, e1:numpy.ndarray, e2:numpy.ndarray)->float: return float(cosine(e1, e2))


    def load_audio(self, file_path):
        """Loads an audio file and ensures it is resampled to 16kHz."""
        audio_input, sample_rate = soundfile.read(file_path)

        # WavLM requires 16kHz audio. If your files vary, resample them first.
        if sample_rate != 16000:
            raise ValueError(f"Audio must be 16kHz, but {file_path} is {sample_rate}Hz. Please resample.")

        return audio_input





