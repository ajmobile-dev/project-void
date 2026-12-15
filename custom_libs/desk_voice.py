"""Streaming speech for the Gemini desk. Callbacks run on a private event loop."""

import asyncio
import html
import os
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import aclosing, suppress
from functools import lru_cache

# Engine: "pocket" (Kyutai Pocket TTS on this machine, the default: no key, no quota) or "google" (Gemini TTS
# with AI_STUDIO_KEY, 100 requests a day on Tier 1). Both give 24 kHz mono PCM16 and the same functions.
ENGINE = os.environ.get("DESK_VOICE_ENGINE", "pocket").strip().lower()
if ENGINE not in ("pocket", "google"):
    ENGINE = "pocket"
if __package__:
    from . import google_tts_service as _google
    from . import pocket_tts_service as _pocket
else:
    import google_tts_service as _google
    import pocket_tts_service as _pocket
tts = _pocket if ENGINE == "pocket" else _google

RATE = tts._RATE
DEFAULT_VOICE = _pocket.DEFAULT_VOICE if ENGINE == "pocket" else "Kore"


@lru_cache(maxsize=64)
def _voices(region):
    if ENGINE == "pocket":  # no regions: the local English voices
        return _pocket._voice_catalog(_pocket.DEFAULT_LANGUAGE)
    return tts._voice_catalog(region)


def list_voices(region: str = "us") -> list[dict]:
    return [v.copy() for v in _voices(region.strip().lower())]


def resolve_voice(voice: str) -> str:
    """The voice to use with this engine: a saved voice from the other engine falls back to the default."""
    voice = (voice or "").strip()
    if ENGINE == "pocket":
        known = voice.lower() in _pocket._VOICES or (voice and os.path.isfile(os.path.expanduser(voice)))
        return voice.lower() if voice.lower() in _pocket._VOICES else (voice if known else DEFAULT_VOICE)
    return voice or DEFAULT_VOICE


def _warm_pocket(voice):
    """Load the local model and voice before the first phrase. Errors surface on the first synthesis instead."""
    with suppress(Exception):
        _pocket.warm(voice)


_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_END = re.compile(r"""[.!?。！？]+["”’')]*(?=\s|$)""")

_SKIP = re.compile(r"^\s*(?:[-*_ ]{3,}|\[[^]]+\]:.*)$")


def _clean(line):
    if "|" in line or _SKIP.match(line):
        return ""
    line = re.sub(
        r"^\s*(?:>\s*)*(?:#{1,6}\s+|(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s*)?)?", "", line
    )
    # Suppress incomplete markup while deltas are arriving.
    line = re.sub(r"(`+).*?(?:\1|$)", " ", line)
    line = re.sub(r"!\[[^\]]*(?:\](?:\([^)]*(?:\)|$)|\[[^]]*\])?|$)", " ", line)
    line = re.sub(r"\[([^\]]+)\](?:\([^)]*(?:\)|$)|\[[^]]*\])?", r"\1", line)
    line = re.sub(r"\[[^\]]*$|<[^>]*(?:>|$)", " ", line)
    line = re.sub(
        r"(?i)(?:https?://|www\.)\S+",
        lambda m: m[0][-1] if m[0][-1] in ".,?!" else " ",
        line,
    )
    line = re.sub(r"[*_~#]+", "", line)
    line = re.sub(r"\s+([.,!?])", r"\1", html.unescape(line))
    return " ".join(line.split()) if any(c.isalnum() for c in line) else ""


class _Text:
    """Retain the incomplete line so split fences, links and code stay hidden."""

    def __init__(self):
        self.line = ""
        self.fence = ""
        self.offset = 0
        self.first = True

    def add(self, delta, final=False, split=True):
        lines = (self.line + delta).split("\n")
        self.line = "" if final else lines[-1]
        for i, line in enumerate(lines):
            complete = final or i < len(lines) - 1
            marker = _FENCE.match(line)
            if self.fence or marker:
                if complete:
                    if not self.fence:
                        self.fence = marker[1]
                    elif (
                        marker
                        and marker[1].startswith(self.fence)
                        and not line[marker.end() :].strip()
                    ):
                        self.fence = ""
                    self.offset = 0
                continue
            if not complete:
                # A trailing URL dot may start a domain suffix, and ! may open an image.
                line = re.sub(
                    r"(?i)(?:https?://|www\.)\S*$|(?:^|\s)!$|^\s*\d+\.$", "", line
                )
            clean = _clean(line)
            while pending := clean[self.offset :].lstrip():
                cut = len(pending) if complete else 0
                if split:
                    stop = _END.search(pending)
                    if stop:
                        cut = stop.end()
                    if self.first:
                        comma = re.search(r"[,，]", pending)
                        words = re.match(r"(?:\S+\s+){11}\S+(?=\s)", pending)
                        for match in (comma, words):
                            if match:
                                cut = min(cut or len(pending), match.end())
                    if len(pending) >= 500 and (not cut or cut > 500):
                        cut = max(0, pending.rfind(" ", 0, 500)) or 500
                if not cut:
                    break
                self.offset = len(clean) - len(pending) + cut
                self.first = False
                yield pending[:cut].strip()
            if complete:
                self.offset = 0


def speakable(markdown: str) -> str:
    return " ".join(_Text().add(markdown, final=True, split=False))


def _client():
    from google import genai

    client = genai.Client(
        api_key=os.environ["AI_STUDIO_KEY"], http_options={"api_version": "v1beta"}
    )

    # Interactions loads its generated schema lazily. Keep that off the audio path.
    _ = client.aio.interactions
    return client


async def _warm_transport(connection):
    """Best effort only. Never hold up synthesis waiting for model metadata."""
    with suppress(Exception):
        client = await asyncio.shield(connection)
        # models.get can use aiohttp while Interactions uses its own HTTPX pool.
        transport = client.aio.interactions.sdk_configuration.async_client
        await transport.get(
            "https://generativelanguage.googleapis.com/v1beta/models/" + _google._MODEL,
            headers={"x-goog-api-key": os.environ["AI_STUDIO_KEY"]},
            follow_redirects=False,
            timeout=3.0,
        )


class Speaker:
    def __init__(
        self,
        voice: str,
        on_audio: Callable[[int, int, str, bytes], None],
        on_phrase_end: Callable[[int, int], None],
        on_done: Callable[[int, str | None], None],
        synth: Callable[[str, str], Iterator[bytes]] | None = None,
    ):
        self._voice, self._synth = resolve_voice(voice) if synth is None else voice, synth
        self._audio, self._end, self._done = on_audio, on_phrase_end, on_done
        self._lock = threading.RLock()
        self._serial = 0
        self._active = None
        self._closed = False
        self._tasks = {}
        self._connection = None
        self._loop = asyncio.new_event_loop()
        self._worker = threading.Thread(
            target=self._run, name="desk-speech", daemon=True
        )
        self._worker.start()

    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            if self._synth is None and ENGINE == "pocket":
                # Load the local model and voice now, off the audio path. There is no connection to keep.
                self._connection = self._loop.run_in_executor(None, _warm_pocket, self._voice)
            elif self._synth is None:
                # Warm the SDK without a synthesis request. Reuse the connection across turns.
                self._connection = self._loop.run_in_executor(None, _client)
                self._warm = self._loop.create_task(_warm_transport(self._connection))
            self._loop.run_forever()
            if self._connection is not None and ENGINE == "pocket":
                self._loop.run_until_complete(asyncio.gather(self._connection, return_exceptions=True))
            elif self._connection is not None:
                self._loop.run_until_complete(self._disconnect())
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            self._loop.run_until_complete(self._loop.shutdown_default_executor())
        finally:
            self._loop.close()

    async def _disconnect(self):
        self._warm.cancel()
        await asyncio.gather(self._warm, return_exceptions=True)
        with suppress(Exception):
            client = await self._connection
            try:
                await client.aio.aclose()
            finally:
                client.close()

    def set_voice(self, voice: str) -> None:
        with self._lock:
            self._voice = resolve_voice(voice) if self._synth is None else voice
        if self._synth is None and ENGINE == "pocket":
            self._loop.call_soon_threadsafe(self._loop.run_in_executor, None, _warm_pocket, self._voice)

    def start(self) -> int:
        with self._lock:
            if self._closed:
                return -1
            self.cancel()
            self._serial += 1
            self._active = self._serial
            self._queue = asyncio.Queue()
            self._finished = False
            self._loop.call_soon_threadsafe(
                self._begin, self._serial, self._voice, self._queue
            )
            return self._serial

    def _begin(self, u, voice, queue):
        task = self._loop.create_task(self._speak(u, voice, queue))
        self._tasks[u] = task
        task.add_done_callback(lambda t: self._complete(u, t))

    def feed(self, utterance: int, markdown_delta: str) -> None:
        with self._lock:
            if utterance == self._active and not self._finished and markdown_delta:
                self._loop.call_soon_threadsafe(self._queue.put_nowait, markdown_delta)

    def finish(self, utterance: int) -> None:
        with self._lock:
            if utterance == self._active and not self._finished:
                self._finished = True
                self._loop.call_soon_threadsafe(self._queue.put_nowait, None)

    def cancel(self) -> None:
        with self._lock:
            if self._active is not None:
                u, self._active = self._active, None
                self._loop.call_soon_threadsafe(self._stop, u)

    def _stop(self, u):
        if task := self._tasks.get(u):
            task.cancel()

    def _complete(self, u, task):
        del self._tasks[u]
        failed = not task.cancelled() and task.exception() is not None
        with self._lock:
            if self._active == u:
                self._active = None
            else:
                failed = False
        with suppress(Exception):  # Do not surface private callback data.
            self._done(u, "Speech synthesis failed" if failed else None)
        if self._closed:
            self._loop.call_soon(self._stop_if_idle)

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self.cancel()
                self._loop.call_soon_threadsafe(self._stop_if_idle)
        if threading.current_thread() != self._worker:
            self._worker.join()

    def _stop_if_idle(self):
        if not self._tasks:
            self._loop.stop()

    async def _chunks(self, client, voice, phrase):
        if self._synth is None:
            source = tts._async_pcm(None if ENGINE == "pocket" else client.aio, voice, phrase)
            async with aclosing(source) as chunks:
                async for chunk in chunks:
                    yield chunk
        else:
            chunks = await asyncio.to_thread(lambda: iter(self._synth(voice, phrase)))
            while (chunk := await asyncio.to_thread(next, chunks, None)) is not None:
                yield chunk

    async def _produce(self, client, voice, phrase, pcm):
        received = False
        async with aclosing(self._chunks(client, voice, phrase)) as chunks:
            async for chunk in chunks:
                if chunk:
                    received = True
                    await pcm.put(chunk)
        if not received:
            raise ValueError("Empty audio")
        await pcm.put(None)

    async def _speak(self, u, voice, queue):
        # Keep at most two phrases outstanding, including buffered audio.
        slots = asyncio.Semaphore(2)
        order = asyncio.Queue()
        text = _Text()
        client = None
        async with asyncio.TaskGroup() as group:
            group.create_task(self._deliver(u, order, slots))
            while True:
                delta = await queue.get()
                for phrase in text.add(delta or "", final=delta is None):
                    await slots.acquire()
                    if self._synth is None and client is None:
                        client = await asyncio.shield(self._connection)
                    pcm = asyncio.Queue(maxsize=32)
                    order.put_nowait((phrase, pcm))
                    group.create_task(self._produce(client, voice, phrase, pcm))
                if delta is None:
                    order.put_nowait(None)
                    break

    async def _deliver(self, u, order, slots):
        index = 0
        while item := await order.get():
            phrase, pcm = item
            while True:
                chunk = await pcm.get()
                with self._lock:
                    if self._active != u:
                        return
                    if chunk is None:
                        self._end(u, index)
                        break
                    self._audio(u, index, phrase, chunk)
            index += 1
            slots.release()
