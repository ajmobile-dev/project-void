#!/usr/bin/env python
import time

from _shell import *
from pocket_tts_utils import (baseTTSModel, emoTTSModel, pocketTTSModel )

test_greeting = "Come here, NOW!"

tts_model:pocketTTSModel = pocketTTSModel()
emo_tts_model:emoTTSModel = emoTTSModel()

emo_tts_model.speak_emote(text=test_greeting,voice="scarlett", emotion="neutral")
for emotion in emo_tts_model.available_emotions():
    print(emotion)
    emo_tts_model.speak_emote(text=test_greeting,voice="scarlett", emotion=emotion)
