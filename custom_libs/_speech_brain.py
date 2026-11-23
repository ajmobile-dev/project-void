#!/usr/bin/env python
import numpy
import torch
from speechbrain.inference.speaker import SpeakerRecognition



verification:SpeakerRecognition = SpeakerRecognition.from_hparams(
    source="speechbrain/spkrec-ecapa-voxceleb",
    #savedir="pretrained_models/spkrec-ecapa-voxceleb"
)


def read_saved(_path:str, _dtype) -> numpy.ndarray:
    return numpy.fromfile(_path, dtype=_dtype)

def compare_audio(audio_array1:numpy.ndarray, audio_array2:numpy.ndarray):
    global verification
    tensor1 = torch.tensor(audio_array1).unsqueeze(0)
    tensor2 = torch.tensor(audio_array2).unsqueeze(0)
    # 4. Create dummy relative length tensors (1.0 means use the full length of the audio)
    lens1 = torch.tensor([1.0])
    lens2 = torch.tensor([1.0])
    # 5. Run the verification
    similarity_score, prediction = verification.verify_batch(tensor1, tensor2, lens1, lens2)
    return similarity_score, prediction