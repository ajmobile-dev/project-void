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

        self.feature_extractor: SpecificFeatureExtractorType = Wav2Vec2FeatureExtractor.from_pretrained(
            "microsoft/wavlm-base-sv")
        self.wavlm_microsoft_model: SpecificPreTrainedModelType = WavLMForXVector.from_pretrained(
            "microsoft/wavlm-base-sv").to(self.device)

        self.pyannote_voice_ids:dict[str,numpy.ndarray] ={
            basename(f,True):self.pyannote_getEmbedding(f)
            for f in listFiles("/python/voice_ids","wav") }

        self.wavlm_microsoft_voice_ids: dict[str, numpy.ndarray] = {
            basename(f, True): self.wavlm_microsoft_getEmbedding(f)
            for f in listFiles("/python/voice_ids", "wav")}

    def pyannote_getEmbedding(self,wav_file_path:str)->numpy.ndarray: return self.inference(wav_file_path).flatten()

    def wavlm_microsoft_getEmbedding(self, wav_file_path: str) -> numpy.ndarray:
        inputs = self.feature_extractor(
            self.load_audio(wav_file_path),
            sampling_rate=16000,
            return_tensors="pt"
        ).to(self.device)
        # 4. Extract embeddings
        with torch.no_grad(): outputs = self.wavlm_microsoft_model(**inputs)
        # The raw x-vector embeddings
        raw_embeddings = outputs.embeddings
        # 5. Normalize the embeddings for downstream tasks (like Cosine Similarity)
        normalized_embeddings = torch.nn.functional.normalize(raw_embeddings, dim=-1)
        # Check the shape: Output shape will be [batch_size, 512]
        print("Embedding Shape:", normalized_embeddings.shape)
        print("Speaker Embedding Vector:", normalized_embeddings[0])
        return normalized_embeddings

    def pyannote_find_id_for(self,o: numpy.ndarray) -> tuple[dict[str, float],list]:
        from operator import itemgetter
        results: list[dict] = []
        for name, data in self.pyannote_voice_ids.items():
            results.append({"id": name, "similarity": self.pyannote_getSimilarity(data, o)})
        return (sorted(results, key=itemgetter("similarity"), reverse=True)[0], results)


    def wavlm_microsoft_find_id_for(self,o: numpy.ndarray) -> tuple[dict[str, float],list]:
        from operator import itemgetter
        results: list[dict] = []
        for name, data in self.wavlm_microsoft_voice_ids.items():
            results.append({"id": name, "similarity": self.wavlm_microsoft_getSimilarity(data, o)})
        return (sorted(results, key=itemgetter("similarity"), reverse=True)[0], results)




    def pyannote_isSimilar(self, e1:numpy.ndarray, e2:numpy.ndarray, threshhold:float=.75)->tuple[bool,float]:
        result:float = self.pyannote_getSimilarity(e1,e2)
        return bool(result >= threshhold) ,result

    def pyannote_getSimilarity(self, e1:numpy.ndarray, e2:numpy.ndarray)->float:
        _similarity = float(self.compare(e1,e2))
        print("similarity:",_similarity,"rounded:",round(round(1-round(_similarity,1),1),1))
        return round(round(1-round(_similarity,1),1),1)

    def wavlm_microsoft_getSimilarity(self, e1: numpy.ndarray, e2: numpy.ndarray) -> float:

        # Process waveforms and extract tensors
        inputs1 = self.feature_extractor(e1.squeeze().flatten(), sampling_rate=16000, return_tensors="pt").to(self.device)
        inputs2 = self.feature_extractor(e2.squeeze().flatten(), sampling_rate=16000, return_tensors="pt").to(self.device)

        with torch.no_grad():
            # Extract x-vector speaker embeddings
            emb1 = self.wavlm_microsoft_model(**inputs1).embeddings
            emb2 = self.wavlm_microsoft_model(**inputs2).embeddings

            # L2-normalize embeddings for stable cosine similarity calculation
            emb1 = torch.nn.functional.normalize(emb1, dim=-1)
            emb2 = torch.nn.functional.normalize(emb2, dim=-1)

            # Compute similarity score
            similarity_tensor = torch.nn.functional.cosine_similarity(emb1, emb2, dim=-1)

        return float(similarity_tensor.cpu().item())

    def pyannote_compare(self, e1:numpy.ndarray, e2:numpy.ndarray)->float: return float(cosine(e1, e2))


    def load_audio(self, file_path):
        """Loads an audio file and ensures it is resampled to 16kHz."""
        audio_input, sample_rate = soundfile.read(file_path)

        # WavLM requires 16kHz audio. If your files vary, resample them first.
        if sample_rate != 16000:
            raise ValueError(f"Audio must be 16kHz, but {file_path} is {sample_rate}Hz. Please resample.")

        return audio_input



    def wavlm_microsoft_compare_wavs(self, file1_path, file2_path):
        # Set the execution device (GPU if available, otherwise CPU)
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        # Initialize the feature extractor and the WavLM X-Vector model
        model_id = "microsoft/wavlm-base-sv"
        feature_extractor = Wav2Vec2FeatureExtractor.from_pretrained(model_id)
        model = WavLMForXVector.from_pretrained(model_id).to(device)
        model.eval()  # Put model in evaluation mode

        # 1. Load your WAV files
        wav1 = self.load_audio(file1_path)
        wav2 = self.load_audio(file2_path)

        # 2. Preprocess the audio using the feature extractor
        inputs = feature_extractor(
            [wav1, wav2],
            padding=True,
            return_tensors="pt",
            sampling_rate=16000
        ).to(self.device)

        # 3. Extract speaker embeddings
        with torch.no_grad():
            outputs = model(**inputs)
            embeddings = outputs.embeddings

            # Normalize the embedding vectors
            embeddings = torch.nn.functional.normalize(embeddings, dim=-1)

        # 4. Calculate Cosine Similarity
        similarity = torch.nn.functional.cosine_similarity(embeddings[0], embeddings[1], dim=-1).item()

        # 5. Determine if they match based on the standard threshold
        # Note: 0.86 is the typical optimal threshold for this model architecture, but adjust as needed.
        threshold = 0.86
        is_same_speaker = similarity >= threshold

        print(f"Similarity Score: {similarity:.4f}")
        print(f"Same speaker: {is_same_speaker}")

        return similarity, is_same_speaker

    # Example execution:
    # compare_wavs("path_to_voice1.wav", "path_to_voice2.wav")



