"""From /python run .venv/bin/python -m pytest tests/test_desk_voice.py."""

import asyncio
import os
import threading
import time
import wave

import pytest

from custom_libs import desk_voice as dv


class Recorder:
    def __init__(self, synth):
        self.events = []
        self.audio = threading.Event()
        self.done = threading.Event()
        self.times = []
        self.s = dv.Speaker("kore", self.chunk, self.end, self.complete, synth)

    def chunk(self, u, i, text, pcm):
        self.times.append(time.monotonic())
        self.events.append((u, i, text, pcm))
        self.audio.set()

    def end(self, u, i):
        self.events.append((u, i))

    def complete(self, u, error):
        self.events.append((u, error, "done"))
        self.done.set()


@pytest.fixture
def google(monkeypatch):
    """Run a test against the Gemini engine; the desk default is Pocket TTS."""
    monkeypatch.setattr(dv, "ENGINE", "google")
    monkeypatch.setattr(dv, "tts", dv._google)
    monkeypatch.setattr(dv, "DEFAULT_VOICE", "Kore")


@pytest.fixture
def pocket(monkeypatch):
    monkeypatch.setattr(dv, "ENGINE", "pocket")
    monkeypatch.setattr(dv, "tts", dv._pocket)
    monkeypatch.setattr(dv, "DEFAULT_VOICE", dv._pocket.DEFAULT_VOICE)


def fake(voice, text):
    yield voice.encode()
    yield text.encode()


def test_clean():
    src = """## Hello, **world**!
- [Visit us](https://test.local) and `secret` listen.
| a | b |
|---|---|
| 1 | 2 |
~~~
secret
~~~
![image](x)
<b>Done.</b> https://test.local"""
    assert dv.speakable(src) == "Hello, world! Visit us and listen. Done."


def test_deltas_and_early_cut():
    r = Recorder(fake)
    s = r.s
    try:
        u = s.start()
        s.feed(u, "Hello, next")
        assert r.audio.wait(2)
        for part in [
            " sentence.\n`",
            "``python\nOops!\n``",
            "`\n[Good",
            "](https://example.org) news.\n| Bad. |\n",
            "End",
        ]:
            s.feed(u, part)
        s.finish(u)
        assert r.done.wait(2)
        assert [e[2] for e in r.events if len(e) == 4 and e[3] == b"kore"] == [
            "Hello,",
            "next sentence.",
            "Good news.",
            "End",
        ]
        assert r.events[-1] == (u, None, "done")
    finally:
        s.close()
        s.close()


def test_words():
    r = Recorder(fake)
    try:
        u = r.s.start()
        r.s.feed(u, "one " * 12 + "two")
        assert r.audio.wait(2)
        assert r.events[0][2].split() == ["one"] * 12
    finally:
        r.s.close()


def test_order_and_prefetch():
    second = threading.Event()
    release = threading.Event()
    calls = []

    def synth(voice, text):
        calls.append(text)
        if text == "First.":
            yield b"aa"
            release.wait(3)
        else:
            second.set()
        yield b"bb"

    r = Recorder(synth)
    try:
        u = r.s.start()
        r.s.feed(u, "First. Second. Third.")
        r.s.finish(u)
        assert second.wait(2) and r.audio.wait(2)
        assert len(calls) == 2
        assert r.events == [(u, 0, "First.", b"aa")]
        release.set()
        assert r.done.wait(2)
        assert [e[1] for e in r.events] == [0, 0, 0, 1, 1, 2, 2, None]
    finally:
        release.set()
        r.s.close()


def test_cancel_stale_voice():
    release = threading.Event()

    def synth(voice, text):
        yield voice.encode()
        if text == "Old.":
            release.wait(2)
            yield b"late"

    r = Recorder(synth)
    try:
        old = r.s.start()
        r.s.set_voice("new")
        r.s.feed(old, "Old.")
        assert r.audio.wait(2)
        start = time.monotonic()
        r.s.cancel()
        assert r.done.wait(0.15)
        assert time.monotonic() - start < 0.15
        release.set()
        r.done.clear()
        u = r.s.start()
        r.s.feed(old, "Ignored.")
        r.s.finish(old)
        r.s.feed(u, "New.")
        r.s.finish(u)
        assert r.done.wait(2)
    finally:
        release.set()
        r.s.close()
    assert r.events == [
        (old, 0, "Old.", b"kore"),
        (old, None, "done"),
        (u, 0, "New.", b"new"),
        (u, 0),
        (u, None, "done"),
    ]


def test_error(capsys):
    def fail(*args):
        raise ValueError("secret-value")

    r = Recorder(fail)
    u = r.s.start()
    r.s.feed(u, "Oops.")
    assert r.done.wait(2)
    r.s.close()
    assert len(r.events) == 1 and r.events[0][1]
    assert "secret-value" not in str((r.events, capsys.readouterr()))


def test_stream_cancel(monkeypatch, google):
    started = threading.Event()
    closed = threading.Event()

    class Client:
        aio = None

        async def aclose(self):
            pass

        def close(self):
            pass

    client = Client()
    client.aio = client

    async def blocked(*args):
        try:
            started.set()
            await asyncio.sleep(5)
            yield b"no"
        finally:
            closed.set()

    monkeypatch.setattr(dv, "_client", lambda: client)
    monkeypatch.setattr(dv.tts, "_async_pcm", blocked)
    r = Recorder(None)
    try:
        u = r.s.start()
        r.s.feed(u, "Blocked.")
        assert started.wait(2)
        r.s.cancel()
        assert closed.wait(0.15)
        assert r.done.wait(1) and r.events == [(u, None, "done")]
    finally:
        r.s.close()


def test_listing(monkeypatch, google):
    calls = []

    def catalog(region):
        calls.append(region)
        return [
            {
                "id": "a",
                "name": "A",
                "personality": "Calm",
                "tone": "Low",
                "gender": "M",
            }
        ]

    monkeypatch.setattr(dv.tts, "_voice_catalog", catalog)
    dv._voices.cache_clear()
    try:
        dv.list_voices("US")[0].clear()
        assert dv.list_voices()[0]["id"] == "a" and calls == ["us"]
    finally:
        dv._voices.cache_clear()


@pytest.mark.skipif(
    os.getenv("DESK_VOICE_LIVE") != "1", reason="explicit live opt-in required"
)
def test_live(tmp_path):
    r = Recorder(None)
    try:
        start = time.monotonic()
        u = r.s.start()
        r.s.feed(u, "Hello from the Gemini desk.")
        r.s.finish(u)
        assert r.done.wait(60)
        assert r.events[-1] == (u, None, "done") and r.times
        path = tmp_path / "desk-voice.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, dv.RATE, 0, "NONE", ""))
            for e in r.events:
                if len(e) == 4:
                    wav.writeframesraw(e[3])
        print(path, "first PCM", round(r.times[0] - start, 3), "seconds")
    finally:
        r.s.close()


def test_character_deltas():
    text = dv._Text()
    src = "Click https://example.com now. See ![ignored](image.png) this.\n1. Yes."
    phrases = [phrase for char in src for phrase in text.add(char)]
    phrases.extend(text.add("", final=True))
    assert phrases == ["Click now.", "See this.", "Yes."]


def test_replacement_and_empty():
    r = Recorder(fake)
    a = r.s.start()
    b = r.s.start()
    r.s.feed(b, "```\nsecret\n```")
    r.s.finish(b)
    r.s.close()
    assert sorted(r.events) == [(a, None, "done"), (b, None, "done")]


def test_warm_transport(monkeypatch, capsys, google):
    from types import SimpleNamespace

    requests = []

    async def get(url, **kwargs):
        requests.append((url, kwargs["follow_redirects"]))
        raise TimeoutError("private-test-key")

    async def check():
        config = SimpleNamespace(async_client=SimpleNamespace(get=get))
        interactions = SimpleNamespace(sdk_configuration=config)
        connection = asyncio.get_running_loop().create_future()
        connection.set_result(
            SimpleNamespace(aio=SimpleNamespace(interactions=interactions))
        )
        await dv._warm_transport(connection)
        assert connection.result().aio.interactions is interactions

    monkeypatch.setenv("AI_STUDIO_KEY", "private-test-key")
    asyncio.run(check())
    assert requests == [
        (
            "https://generativelanguage.googleapis.com/v1beta/models/" + dv.tts._MODEL,
            False,
        )
    ]
    assert "private-test-key" not in str(capsys.readouterr())


def test_pocket_voices(pocket):
    dv._voices.cache_clear()
    try:
        ids = [v["id"] for v in dv.list_voices("us")]
        assert "alba" in ids and "estelle" not in ids  # English voices only
        assert sorted(dv.list_voices()[0]) == ["gender", "id", "name", "personality", "tone"]
    finally:
        dv._voices.cache_clear()
    assert dv.resolve_voice("Kore") == "alba"  # a saved Google voice falls back
    assert dv.resolve_voice("Marius") == "marius"
    assert dv.resolve_voice("") == "alba"


def test_pocket_stream_cancel(monkeypatch, pocket):
    started = threading.Event()
    closed = threading.Event()
    clients = []

    async def blocked(client, voice, phrase):
        clients.append((client, voice))
        try:
            started.set()
            await asyncio.sleep(5)
            yield b"no"
        finally:
            closed.set()

    monkeypatch.setattr(dv, "_warm_pocket", lambda voice: None)
    monkeypatch.setattr(dv._pocket, "_async_pcm", blocked)
    r = Recorder(None)
    try:
        u = r.s.start()
        r.s.feed(u, "Blocked.")
        assert started.wait(2)
        r.s.cancel()
        assert closed.wait(0.15)
        assert r.done.wait(1) and r.events == [(u, None, "done")]
        assert clients == [(None, "alba")]  # no Google client, voice resolved
    finally:
        r.s.close()


@pytest.mark.skipif(
    os.getenv("DESK_VOICE_LIVE") != "1", reason="explicit live opt-in required"
)
def test_pocket_live(pocket):
    r = Recorder(None)
    try:
        u = r.s.start()
        r.s.feed(u, "Hello from the local voice. ")
        r.s.finish(u)
        assert r.done.wait(60) and r.events[-1] == (u, None, "done")
        pcm = b"".join(e[3] for e in r.events if len(e) == 4)
        assert len(pcm) > dv.RATE  # at least half a second of 16-bit audio
    finally:
        r.s.close()
