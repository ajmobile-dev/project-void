"""Kyutai Pocket TTS on this machine: the same functions as google_tts_service, with no key, quota or network.

The model runs on the CPU and is loaded once per language on first use (a few seconds). Its weights come from
Hugging Face the first time and are cached after that. Output is the same as Google's: raw 24 kHz mono signed
16-bit little-endian PCM, or a WAV of it.

    pocket_tts_listings()                 voices for the default language (english), like google_tts_listings
    toVoiceStream("alba", parts)          PCM chunks while text fragments arrive
    toVoice("alba", "Hello.")             one WAV
    _async_pcm(None, "alba", phrase)      async counterpart for cancellable desk playback (client is unused)

Region and Google's voice API (persona, pitch, catalog paging, AI_STUDIO_KEY) have no counterpart here; voices are
grouped by language instead. A voice is a catalog ID such as "alba", or a path to a .wav or .safetensors voice prompt.
Set POCKET_TTS_THREADS to give torch more CPU threads for synthesis.
"""

import asyncio
import io
import os
import re
import struct
import threading
import wave
from collections import deque
from collections.abc import Generator
from contextlib import closing
from pathlib import Path

DEFAULT_LANGUAGE = "english"
DEFAULT_VOICE = "alba"

# Kyutai's predefined voices. Gender and source are from the published recordings; language is the speaker's own.
_VOICES = {
    "alba": ("female", "Alba Mackenna, casual", "english"),
    "anna": ("female", "VCTK p228", "english"),
    "azelma": ("female", "VCTK p303", "english"),
    "bill_boerst": ("male", "Voice Zero", "english"),
    "caro_davy": ("female", "Voice Zero", "english"),
    "charles": ("male", "VCTK p254", "english"),
    "cosette": ("female", "Expresso, confused", "english"),
    "eponine": ("female", "VCTK p262", "english"),
    "eve": ("female", "VCTK p361", "english"),
    "fantine": ("female", "VCTK p244", "english"),
    "george": ("male", "VCTK p315", "english"),
    "jane": ("female", "VCTK p339", "english"),
    "javert": ("male", "voice donation", "english"),
    "jean": ("male", "EARS p010, freeform", "english"),
    "marius": ("male", "voice donation", "english"),
    "mary": ("female", "VCTK p333", "english"),
    "michael": ("male", "VCTK p360", "english"),
    "paul": ("male", "VCTK p259", "english"),
    "peter_yearsley": ("male", "Voice Zero", "english"),
    "stuart_bell": ("male", "Voice Zero", "english"),
    "vera": ("female", "VCTK p229", "english"),
    "daan": ("male", "CML-TTS", "dutch"),
    "estelle": ("female", "Unmute", "french"),
    "giovanni": ("male", "Common Voice", "italian"),
    "juergen": ("male", "de-DE", "german"),
    "lola": ("female", "Common Voice", "spanish"),
    "rafael": ("male", "enhanced recording", "portuguese"),
}


def pocket_tts_listings(language: str = DEFAULT_LANGUAGE) -> list[dict]:
    """Return voices for a language (english, french, german, italian, spanish, portuguese, dutch) or 'all'.

    Same four fields as google_tts_listings: name is the display name, personality is the recording it was
    made from, and tone is the speaker's language. Use _voice_catalog for the IDs that toVoice takes.
    """
    return [{k: v for k, v in row.items() if k != "id"} for row in _voice_catalog(language)]


def _voice_catalog(language: str = DEFAULT_LANGUAGE) -> list[dict]:
    """Voices with their synthesis IDs, sorted by name. Nothing is downloaded."""
    language = language.strip().lower()
    if language != "all" and language not in {v[2] for v in _VOICES.values()}:
        raise ValueError(f"Unknown language {language!r}: expected one of {_languages()} or 'all'")
    rows = [
        {"id": vid, "gender": gender, "name": vid.replace("_", " ").title(), "personality": source, "tone": lang}
        for vid, (gender, source, lang) in _VOICES.items()
        if language == "all" or lang == language
    ]
    return sorted(rows, key=lambda voice: voice["name"].casefold())


def _languages() -> list[str]:
    return sorted({v[2] for v in _VOICES.values()})


_RATE = 24_000
_DELAY = _RATE * 150 // 1000
_BOUNDARY = re.compile(r'[.!?。！？]+["”’\')]*(?=\s|$)|\n+')

_LOCK = threading.RLock()  # the model is not thread-safe: one synthesis at a time
_MODELS: dict = {}
_STATES: dict = {}


def _model(language: str = DEFAULT_LANGUAGE):
    """The Pocket TTS model for a language, loaded once."""
    with _LOCK:
        model = _MODELS.get(language)
        if model is None:
            import torch
            from pocket_tts import TTSModel

            threads = os.getenv("POCKET_TTS_THREADS", "").strip()
            if threads.isdigit() and int(threads) > 0:
                torch.set_num_threads(int(threads))
            model = TTSModel.load_model(language=language)
            if model.sample_rate != _RATE:
                raise RuntimeError(f"Pocket TTS returned {model.sample_rate} Hz audio; {_RATE} Hz expected")
            _MODELS[language] = model
        return model


def _voice_state(voice: str):
    """Model and conditioning state for a catalog voice or a .wav/.safetensors prompt, cached."""
    voice = voice.strip()
    vid = voice.lower()
    if vid in _VOICES:
        language = _VOICES[vid][2]
        key = (language, vid)
        prompt = vid
    elif Path(voice).expanduser().is_file():
        language = DEFAULT_LANGUAGE
        path = Path(voice).expanduser().resolve()
        key = (language, str(path))
        prompt = path
    else:
        raise ValueError(f"Unknown voice {voice!r}: use a catalog ID such as {DEFAULT_VOICE!r} or a voice file")
    with _LOCK:
        model = _model(language)
        state = _STATES.get(key)
        if state is None:
            state = _STATES[key] = model.get_state_for_audio_prompt(prompt)
        return model, state


def warm(voice: str = DEFAULT_VOICE) -> None:
    """Load the model and the voice ahead of the first phrase (the desk calls this when voice is turned on)."""
    _voice_state(voice)


def _phrases(parts: Generator[str, None, None]) -> Generator[str, None, None]:
    """Join exact text deltas until punctuation, a size limit, or end of input."""
    pending = ""
    for part in parts:
        if not isinstance(part, str):
            raise TypeError("Each text fragment must be a string")
        pending += part
        while pending:
            match = _BOUNDARY.search(pending, 0, 501)
            if match:
                end = match.end()
            elif len(pending) >= 500:
                end = max(0, pending.rfind(" ", 0, 500)) or 500
            else:
                break
            phrase, pending = pending[:end].strip(), pending[end:].lstrip()
            if phrase:
                yield phrase
    if pending.strip():
        yield pending.strip()


def _s16(chunk) -> bytes:
    """A float tensor chunk in -1..1 as signed 16-bit little-endian PCM."""
    return (chunk.reshape(-1).clamp(-1.0, 1.0) * 32767.0).round().numpy().astype("<i2").tobytes()


def _pcm(voice: str, phrase: str, stop: threading.Event | None = None) -> Generator[bytes, None, None]:
    model, state = _voice_state(voice)
    received = False
    with _LOCK:
        for chunk in model.generate_audio_stream(state, phrase, stop=stop):
            data = _s16(chunk)
            if data:
                received = True
                yield data
    if not received and not (stop and stop.is_set()):
        raise RuntimeError("Pocket TTS returned no audio")


def toVoiceStream(voice: str, text: Generator[str, None, None], echo: float = 0.0) -> Generator[bytes, None, None]:
    """Yield raw 24 kHz mono signed 16-bit little-endian PCM, without WAV headers.

    Supply a voice ID such as alba or a voice file. Preserve spaces in text fragments. Each completed phrase is
    synthesized before reading more input. Echo adds a single 150 ms delayed copy at gain 0..1 across chunk
    boundaries. Close the generator when stopping early so the model is free for the next phrase.
    """
    if not isinstance(voice, str) or not voice.strip():
        raise ValueError("A voice name or ID is required")
    if not 0.0 <= echo <= 1.0:
        raise ValueError("echo must be between 0 and 1")
    if isinstance(text, (str, bytes)):
        raise TypeError("Pass a generator of strings or use toVoice for one string")
    _voice_state(voice)  # fail on an unknown voice before reading any text

    delay = deque([0] * _DELAY) if echo else None
    played = False
    for phrase in _phrases(text):
        with closing(_pcm(voice, phrase)) as chunks:
            for chunk in chunks:
                if delay is None:
                    yield chunk
                    continue
                mixed = bytearray(len(chunk))
                for i, (sample,) in enumerate(struct.iter_unpack("<h", chunk)):
                    value = sample + round(echo * delay.popleft())
                    delay.append(sample)
                    struct.pack_into("<h", mixed, 2 * i, max(-32768, min(32767, value)))
                played = True
                yield bytes(mixed)
    if delay is not None and played:
        yield struct.pack(f"<{_DELAY}h", *(round(echo * x) for x in delay))


def toVoice(voice: str, text: str, echo: float = 0.0) -> bytes:
    """Return a complete 24 kHz mono PCM16 WAV. Echo has the same meaning as in toVoiceStream."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, _RATE, 0, "NONE", "not compressed"))
        for chunk in toVoiceStream(voice, (part for part in (text,)), echo):
            wav.writeframesraw(chunk)
    return output.getvalue()


async def _async_pcm(client, voice: str, phrase: str):
    """Async counterpart for cancellable desk playback. `client` is accepted for google_tts_service parity and
    ignored. Synthesis runs on a worker thread; closing or cancelling this generator stops it within one chunk."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    stop = threading.Event()

    def put(item) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:  # the loop closed: nobody is listening any more
            stop.set()

    def work() -> None:
        try:
            for chunk in _pcm(voice, phrase, stop):
                if stop.is_set():
                    break
                put(chunk)
            put(None)
        except Exception as exc:  # noqa: BLE001 - re-raised on the awaiting side
            put(exc)

    loop.run_in_executor(None, work)
    try:
        while (item := await queue.get()) is not None:
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        stop.set()
