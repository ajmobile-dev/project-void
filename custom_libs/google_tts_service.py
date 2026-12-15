"""Gemini TTS with AI_STUDIO_KEY. Listing uses requests, synthesis uses google-genai."""

import base64
import io
import os
import re
import struct
import wave
from collections import deque
from collections.abc import Generator
from contextlib import closing

import requests


def google_tts_listings(reigion: str = "us") -> list[dict]:
    """Return voices by two-letter region (us, gb, ca). Use 'all' for every region.

    The requested keyword spelling is retained. Personality is Google's persona,
    tone is pitch, and name is the display name (not a unique synthesis ID).
    """
    return [
        {k: v for k, v in row.items() if k != "id"} for row in _voice_catalog(reigion)
    ]


def _voice_catalog(region: str) -> list[dict]:
    """Preserve synthesis IDs for callers that need unambiguous voice selection."""
    region = region.strip().upper()
    if region == "UK":
        region = "GB"
    if region != "ALL" and not (
        len(region) == 2 and region.isascii() and region.isalpha()
    ):
        raise ValueError("Expected a two-letter region code or 'all'")

    key = os.getenv("AI_STUDIO_KEY", "").strip()
    if not key:
        raise RuntimeError("AI_STUDIO_KEY is not set")

    params = {"page_size": "100"}
    if region != "ALL":
        params["region_code"] = region

    voices = {}
    seen_tokens = set()
    with requests.Session() as session:
        while True:
            response = session.get(
                "https://generativelanguage.googleapis.com/v1beta/voices",
                headers={"x-goog-api-key": key},
                params=params,
                timeout=(5, 20),
                allow_redirects=False,
            )
            if response.status_code != 200:
                raise RuntimeError(
                    f"Gemini voice listing failed (HTTP {response.status_code})"
                )
            page = response.json()
            for voice in page.get("voices", []):
                if region != "ALL" and voice.get("region_code") != region:
                    continue
                voices[voice["id"]] = {
                    "id": voice["id"],
                    "gender": voice.get("gender"),
                    "name": voice.get("display_name") or voice["id"],
                    "personality": voice.get("persona"),
                    "tone": voice.get("pitch"),
                }
            token = page.get("next_page_token")
            if not token:
                break
            if token in seen_tokens:
                raise RuntimeError("Gemini returned a repeated page token")
            seen_tokens.add(token)
            params["page_token"] = token

    return sorted(voices.values(), key=lambda voice: voice["name"].casefold())


_MODEL = "gemini-3.8-flash-lite-tts"
_RATE = 24_000
_DELAY = _RATE * 150 // 1000
_BOUNDARY = re.compile(r'[.!?。！？]+["”’\')]*(?=\s|$)|\n+')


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


def _pcm(client, voice: str, phrase: str) -> Generator[bytes, None, None]:
    stream = client.interactions.create(**_speech_request(voice, phrase))
    yield from _read_pcm(stream)


def _speech_request(voice: str, phrase: str) -> dict:
    return {
        "model": _MODEL,
        "input": [
            {"type": "user_input", "content": [{"type": "text", "text": phrase}]}
        ],
        "generation_config": {"speech_config": [{"voice": voice}]},
        "response_format": {
            "type": "audio",
            "mime_type": "audio/l16",
            "sample_rate": _RATE,
        },
        "stream": True,
        "store": False,
        "timeout": 45,
    }


def _read_pcm(stream):
    received = completed = False
    with closing(stream):
        for event in stream:
            if event.event_type == "step.delta" and event.delta.type == "audio":
                data = _audio_bytes(event)
                if data:
                    received = True
                    yield data
            elif event.event_type == "interaction.completed":
                completed = True
            elif event.event_type in (
                "error",
                "interaction.failed",
                "interaction.cancelled",
            ):
                raise RuntimeError(f"Gemini synthesis failed ({event.event_type})")
    if not completed or not received:
        raise RuntimeError("Gemini returned empty or incomplete audio")


def toVoiceStream(
    voice: str, text: Generator[str, None, None], echo: float = 0.0
) -> Generator[bytes, None, None]:
    """Yield raw 24 kHz mono signed 16-bit little-endian PCM, without WAV headers.

    Supply a Gemini voice such as Kore or a voice ID. Preserve spaces in text
    fragments. Each completed phrase is synthesized before reading more input.
    Echo adds a single 150 ms delayed copy at gain 0..1 across chunk boundaries.
    Close the generator when stopping early to release the active HTTP stream.
    """
    if not isinstance(voice, str) or not voice.strip():
        raise ValueError("A voice name or ID is required")
    if not 0.0 <= echo <= 1.0:
        raise ValueError("echo must be between 0 and 1")
    if isinstance(text, (str, bytes)):
        raise TypeError("Pass a generator of strings or use toVoice for one string")
    key = os.getenv("AI_STUDIO_KEY", "").strip()
    if not key:
        raise RuntimeError("AI_STUDIO_KEY is not set")

    from google import genai

    delay = deque([0] * _DELAY) if echo else None
    played = False
    with genai.Client(api_key=key, http_options={"api_version": "v1beta"}) as client:
        for phrase in _phrases(text):
            with closing(_pcm(client, voice.strip(), phrase)) as chunks:
                for chunk in chunks:
                    if delay is None:
                        yield chunk
                        continue
                    mixed = bytearray(len(chunk))
                    for i, (sample,) in enumerate(struct.iter_unpack("<h", chunk)):
                        value = sample + round(echo * delay.popleft())
                        delay.append(sample)
                        struct.pack_into(
                            "<h", mixed, 2 * i, max(-32768, min(32767, value))
                        )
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


def _audio_bytes(event) -> bytes:
    data = base64.b64decode(event.delta.data, validate=True)
    if len(data) % 2:
        raise RuntimeError("Incomplete 16-bit PCM sample from Gemini")
    return data


async def _async_pcm(client, voice: str, phrase: str):
    """Async counterpart for cancellable desk playback."""
    stream = await client.interactions.create(**_speech_request(voice, phrase))
    received = False
    async with stream:
        async for event in stream:
            if event.event_type == "step.delta" and event.delta.type == "audio":
                data = _audio_bytes(event)
                if data:
                    received = True
                    yield data
            elif event.event_type == "interaction.completed" and received:
                return
            elif event.event_type in (
                "error",
                "interaction.failed",
                "interaction.cancelled",
            ):
                break
    raise RuntimeError("Gemini returned empty or incomplete audio")
