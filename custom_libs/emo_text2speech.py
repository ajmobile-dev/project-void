import logging
from torch import Tensor
from _audio import *
from _shell import *
from pocket_tts import TTSModel
from emotts import EmoTTS


logger = logging.getLogger('pocket_tts')
logger.setLevel(level=logging.ERROR)
logging.disable()

st=time.time()
emo_tts_model = EmoTTS( weights="/python/_custom_libs/SouraTTS.pt", meta="/python/_custom_libs/SouraTTS.json")
pocket_tts_model = TTSModel.load_model()
printTotalRuntime(st,"models loaded")


emotions:list[str] = ["angry", "disgust", "fear", "happy", "neutral", "sad"]
safetensors_dir:str="/python/safetensors"
safetensors:dict[str,str]= { basename(fp,True):fp for fp in listFiles(safetensors_dir,".safetensors")}
safetensor_names:set[str]= set(safetensors.keys())




