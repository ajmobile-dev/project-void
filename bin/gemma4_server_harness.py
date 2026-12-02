#!/python/.venv/bin/python
"""
Live test harness for the broker, custom_libs/gemma4_server.py, against a running llama-server.

It starts the broker the way production does (bin/gemma-server.start), connects with a Pyro5
proxy like the UIs, and calls every inference endpoint with generated inputs: text, a PNG and a
JPEG with known contents, an MJPEG clip, and speech made with espeak-ng. Each case records
pass/fail checks, timings and an output preview.

    bin/gemma4_server_harness.py --llama-url http://127.0.0.1:18080
    bin/gemma4_server_harness.py --llama-url http://127.0.0.1:8080 --only image,audio

Output: <out>/results.json, <out>/results.md and <out>/broker.log
(default out: research/luther/gemma4_server-harness/<timestamp>).

Nothing here changes gemma4_server.py. The broker listens on --port (0.0.0.0, as
gemma-server.start does) for the length of the run, and is stopped at the end.

Author: Luther (Claude, Claude Code), 2026-11-28.
"""

import argparse
import base64
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy
import Pyro5.api
import Pyro5.errors
import requests
import soundfile
from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parent.parent
PERSONA = REPO / "configs/personas/core-persona-1.json"
EMOTIONS = {"angry", "disgust", "fear", "happy", "neutral", "sad"}
SPEECH = "The secret word is banana. The number is forty two."


# --------------------------------------------------------------------------- inputs

def font(size):
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        if os.path.exists(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def shapes_image(fmt: str) -> bytes:
    im = Image.new("RGB", (800, 500), "white")
    d = ImageDraw.Draw(im)
    d.ellipse((60, 80, 300, 320), fill="red")
    d.rectangle((420, 90, 660, 330), fill="blue")
    d.text((250, 370), "VOID 42", fill="black", font=font(80))
    buf = io.BytesIO()
    im.save(buf, format=fmt)
    return buf.getvalue()


def mjpeg_clip(frames: int = 6) -> bytes:
    """A red ball moving from the left edge to the right edge: concatenated JPEG frames."""
    out = b""
    for i in range(frames):
        im = Image.new("RGB", (640, 360), "white")
        x = 40 + int(i * (640 - 160) / (frames - 1))
        ImageDraw.Draw(im).ellipse((x, 120, x + 80, 200), fill="red")
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
        out += buf.getvalue()
    return out


def speech_wav(tmp: Path) -> tuple[numpy.ndarray, int]:
    wav = tmp / "speech.wav"
    subprocess.run(["espeak-ng", "-s", "140", "-w", str(wav), SPEECH], check=True, capture_output=True)
    audio, sr = soundfile.read(wav, dtype="float32")
    return audio, sr


# --------------------------------------------------------------------------- harness

class Case:
    def __init__(self, name, group, func):
        self.name, self.group, self.func = name, group, func


class Run:
    def __init__(self, uri, llama_url, tmp, log_path=None):
        self.uri, self.llama_url, self.tmp, self.log_path = uri, llama_url, tmp, log_path
        self.persona = PERSONA.read_text().strip()
        self.results = []

    def proxy(self):
        p = Pyro5.api.Proxy(self.uri)
        p._pyroTimeout = 600
        return p

    def msgs(self, prompt):
        return [{"role": "developer", "content": self.persona}, {"role": "user", "content": prompt}]

    def run(self, case: Case):
        checks, info = [], {}

        def check(name, ok, detail=""):
            checks.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})

        t0 = time.time()
        error = None
        try:
            case.func(self, check, info)
        except Exception as e:
            remote = "".join(Pyro5.errors.get_pyro_traceback(type(e), e, e.__traceback__)) if hasattr(e, "_pyroTraceback") else ""
            error = f"{type(e).__name__}: {e}"
            info["traceback"] = (remote or traceback.format_exc())[-3000:]
        secs = time.time() - t0
        status = "error" if error else ("pass" if checks and all(c["ok"] for c in checks) else "fail")
        r = {"name": case.name, "group": case.group, "status": status, "seconds": round(secs, 2),
             "error": error, "checks": checks, "info": info}
        self.results.append(r)
        mark = {"pass": "PASS", "fail": "FAIL", "error": "ERR "}[status]
        print(f"[{mark}] {case.name:44s} {secs:6.1f}s  {error or ''}", flush=True)
        for c in checks:
            if not c["ok"]:
                print(f"        x {c['check']}: {c['detail'][:160]}", flush=True)
        return r


def text_of(resp):
    try:
        return (resp["choices"][0]["message"].get("content") or "").strip()
    except Exception:
        return ""


def preview(s, n=300):
    return " ".join(str(s).split())[:n]


WORDS = {2: "two", 4: "four", 6: "six", 8: "eight", 42: "forty"}


def has_number(text, n):
    """The model may answer 4 or Four: both are right."""
    low = str(text).lower()
    return str(n) in low or WORDS.get(n, "@@") in low


# --------------------------------------------------------------------------- cases

def t_server_props(run, check, info):
    p = requests.get(run.llama_url + "/props", timeout=10).json()
    s = requests.get(run.llama_url + "/slots", timeout=10)
    info.update(model=Path(p.get("model_path", "?")).name, total_slots=p.get("total_slots"),
                n_ctx=(p.get("default_generation_settings") or {}).get("n_ctx"), modalities=p.get("modalities"),
                slots_endpoint=s.status_code)
    if getattr(run, "media_url", ""):
        p = requests.get(run.media_url + "/props", timeout=10).json()
        info.update(media_model=Path(p.get("model_path", "?")).name, media_modalities=p.get("modalities"))
    check("llama-server reports n_ctx", info["n_ctx"])
    check("vision available", (p.get("modalities") or {}).get("vision"))
    check("audio available", (p.get("modalities") or {}).get("audio"))


def t_budget_and_tokens(run, check, info):
    px = run.proxy()
    n = px.get_effective_n_ctx()
    info["effective_n_ctx"] = n
    check("effective n_ctx > 0", n > 0, n)
    c = px.count_text_tokens("Hello world, this is a token count test.")
    info["tokens"] = c
    check("count_text_tokens 5..20", 5 <= c <= 20, c)
    before = px.configure_token_budget()
    after = px.configure_token_budget(max_n_ctx=4096)
    restored = px.configure_token_budget(max_n_ctx=before["effective_n_ctx"])
    info.update(before=before, after=after)
    check("configure_token_budget lowers n_ctx", after["effective_n_ctx"] == min(4096, n), after)
    check("configure_token_budget restores", restored["effective_n_ctx"] == before["effective_n_ctx"], restored)


def t_context_bank(run, check, info):
    px = run.proxy()
    px.clear_context_bank()
    a = px.add_to_context_bank("notes.txt", "The launch code is ZEBRA-7.")
    check("small file accepted", a["accepted"], a["message"])
    big = "word " * 60000
    b = px.add_to_context_bank("huge.txt", big)
    check("oversized file rejected", not b["accepted"], b["message"])
    st = px.get_context_bank_status()
    info["status"] = st
    check("status lists notes.txt", "notes.txt" in st["files"], st)
    out = px.inference(run.msgs("What is the launch code in my uploaded notes? Reply with the code only."), 40)
    info["answer"] = preview(out)
    check("model sees the Context Bank", "ZEBRA" in out.upper(), out)
    check("remove", px.remove_from_context_bank("notes.txt"))
    check("clear", px.clear_context_bank()["cleared"])


def t_telemetry(run, check, info):
    tel = run.proxy().get_token_telemetry(run.msgs("Hi there"), 256)
    info.update(tel)
    check("telemetry has prompt tokens", tel["total_prompt_tokens"] > 0, tel)
    check("nothing dropped", tel["messages_dropped"] == 0, tel)


def t_inference(run, check, info):
    t = time.time()
    out = run.proxy().inference(run.msgs("What is 7 times 6? Reply with the number only."), 64)
    info.update(seconds=round(time.time() - t, 2), output=preview(out))
    check("non-empty", out)
    check("answer is 42", has_number(out, 42), out)
    check("no template tokens leak", not re.search(r"<(start|end)_of_turn|<\|turn|<turn>", out), out)


def t_response_object(run, check, info):
    r = run.proxy().inference_and_get_response_object(run.msgs("Name three primary colours, comma separated."), 64)
    m = r["choices"][0]["message"]
    info.update(finish=r["choices"][0].get("finish_reason"), usage=r.get("usage"), timings=r.get("timings"),
                content=preview(m.get("content")), reasoning_chars=len(m.get("reasoning_content") or ""))
    check("OpenAI-shaped dict", "choices" in r and "message" in r["choices"][0])
    check("content non-empty", m.get("content"))
    check("thinking is off (no reasoning_content)", not m.get("reasoning_content"), f"{info['reasoning_chars']} chars")


def t_emote(run, check, info):
    r = run.proxy().emote_inference(run.msgs("I just won the lottery! How do you feel about that?"), 128)
    raw = text_of(r)
    info["raw"] = preview(raw)
    try:
        j = json.loads(raw)
    except Exception as e:
        check("content is JSON", False, f"{e}: {raw[:200]}")
        return
    check("content is JSON", True)
    check("emotion in enum", j.get("emotion") in EMOTIONS, j.get("emotion"))
    check("statement non-empty", (j.get("statement") or "").strip(), j)
    check("lottery win reads as happy", j.get("emotion") == "happy", j.get("emotion"))


def t_emote_stream(run, check, info):
    gen = run.proxy().emote_inference(run.msgs("Someone broke my favourite mug."), 128, stream=True)
    chunks = list(gen)
    text = "".join(((c.get("choices") or [{}])[0].get("delta") or {}).get("content") or "" for c in chunks)
    info.update(chunks=len(chunks), text=preview(text))
    check("stream yields chunks", chunks)
    try:
        j = json.loads(text)
        check("streamed JSON parses", True)
        check("emotion in enum", j.get("emotion") in EMOTIONS, j.get("emotion"))
    except Exception as e:
        check("streamed JSON parses", False, f"{e}: {text[:200]}")


def t_stream(run, check, info):
    t = time.time()
    first = None
    parts = []
    for d in run.proxy().stream_inference(run.msgs("Count from one to ten in words, separated by spaces."), 64):
        if first is None:
            first = time.time() - t
        parts.append(d)
    text = "".join(parts)
    info.update(first_token_s=round(first or -1, 2), deltas=len(parts), text=preview(text))
    check("several deltas", len(parts) > 3, len(parts))
    check("mentions ten", "ten" in text.lower(), text)


def t_sentences(run, check, info):
    prompt = ("In three short sentences, tell me about Dr. Smith, who works at Acme Inc. on Main St. "
              "Use the abbreviations Dr., Inc. and St. exactly as written.")
    t = time.time()
    first = None
    sents = []
    for s in run.proxy().stream_sentence_inference(run.msgs(prompt), 160):
        if first is None:
            first = time.time() - t
        sents.append(s)
    info.update(first_sentence_s=round(first or -1, 2), sentences=sents)
    check("at least two sentences", len(sents) >= 2, sents)
    # titles never end a sentence; "Inc." and "St." may ("... at Acme Inc. He works ..."), 2026-12-01
    bad = [s for s in sents[:-1] if s.lower().rsplit(" ", 1)[-1] in {"dr.", "mr.", "mrs.", "ms.", "prof."}]
    check("no split after a title (Dr., Mr. ...)", not bad, bad)
    check("sentences are non-empty", all(s.strip() for s in sents), sents)


def t_dual(run, check, info):
    tokens, sents = [], []
    for item in run.proxy().stream_dual_inference(run.msgs("Give me two sentences about the moon."), 120):
        (tokens if item["type"] == "token" else sents).append(item["text"])
    joined_tokens = " ".join("".join(tokens).split())
    joined_sents = " ".join(" ".join(sents).split())
    info.update(tokens=len(tokens), sentences=sents)
    check("tokens and sentences both arrive", tokens and sents)
    check("sentences reassemble the token text", joined_tokens == joined_sents,
          f"tokens={joined_tokens[:120]!r} sentences={joined_sents[:120]!r}")


def _image(run, check, info, fmt):
    r = run.proxy().image_inference("List the shapes with their colours, and read the text in this image.",
                                     shapes_image(fmt))
    out = text_of(r)
    info.update(output=preview(out), timings=r.get("timings"))
    low = out.lower()
    check("red circle", "red" in low and "circle" in low, out)
    check("blue square/rectangle", "blue" in low and ("square" in low or "rectangle" in low), out)
    check("reads VOID 42", "void" in low and "42" in low, out)


def t_image_png(run, check, info):
    _image(run, check, info, "PNG")


def t_image_jpeg(run, check, info):
    _image(run, check, info, "JPEG")


def t_image_garbage(run, check, info):
    px = run.proxy()
    try:
        px.image_inference("What is this?", b"this is not an image")
        check("garbage bytes raise an error", False, "no error")
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        check("garbage bytes raise an error", True)
        check("client gets the real error, not a Pyro SerializeError", "SerializeError" not in type(e).__name__, info["error"])
    out = px.inference(run.msgs("Say OK."), 8)
    check("broker still answers afterwards", out, out)


def t_video(run, check, info):
    r = run.proxy().video_inference("These are frames from a short video in order. What moves, and in which direction?",
                                    mjpeg_clip())
    out = text_of(r)
    info.update(output=preview(out), timings=r.get("timings"))
    low = out.lower()
    check("sees a red ball/circle", "red" in low and ("ball" in low or "circle" in low or "dot" in low), out)
    check("direction: left to right", "right" in low, out)


def t_video_swapped(run, check, info):
    r = run.proxy().video_inference(mjpeg_clip(), "What colour is the moving object?")
    out = text_of(r)
    info["output"] = preview(out)
    check("swapped arguments still work", "red" in out.lower(), out)


def t_video_v2(run, check, info):
    r = run.proxy().video_inference_v2("What colour is the moving object?", mjpeg_clip())
    check("video_inference_v2 alias works", "red" in text_of(r).lower(), text_of(r))


def t_video_payload(run, check, info):
    history = [{"role": "developer", "content": run.persona},
               {"role": "user", "content": "Next I will send frames from a short video, in order. "
                                           "What moves, and in which direction?"}]
    # Note: "I am going to show you my camera" fails on E2B and E4B (0/3) even in video_inference;
    # the models need to be told the images are frames in order.
    r = run.proxy().video_inference_payload(history, mjpeg_clip())
    out = text_of(r)
    info["output"] = preview(out)
    check("answers about the clip", "right" in out.lower() or "red" in out.lower(), out)


def _audio(run, check, info, audio, sr, dtype):
    arr = audio.astype(dtype) if dtype == "float32" else (numpy.clip(audio, -1, 1) * 32767).astype(dtype)
    r = run.proxy().audio_inference("Transcribe this audio exactly.", arr.tobytes(), sr, str(arr.dtype), arr.shape)
    out = text_of(r)
    info.update(output=preview(out), dtype=dtype, sample_rate=sr, timings=r.get("timings"))
    low = out.lower()
    check("hears 'banana'", "banana" in low, out)
    check("hears forty two", "42" in low or "forty" in low, out)


def t_audio_f32(run, check, info):
    _audio(run, check, info, *speech_wav(run.tmp), "float32")


def t_audio_i16(run, check, info):
    _audio(run, check, info, *speech_wav(run.tmp), "int16")


def t_audio_stereo(run, check, info):
    audio, sr = speech_wav(run.tmp)
    st = numpy.stack([audio, audio])  # (2, N): channels first
    r = run.proxy().audio_inference("Transcribe this audio exactly.", st.tobytes(), sr, "float32", st.shape)
    out = text_of(r)
    info["output"] = preview(out)
    check("stereo (2, N) works", "banana" in out.lower(), out)


def t_audio_input(run, check, info):
    audio, sr = speech_wav(run.tmp)
    history = [{"role": "developer", "content": "Transcribe the user's speech exactly. Reply with the transcript only."}]
    out = run.proxy().audio_input_inference(history, audio.tobytes(), sr, "float32", audio.shape)
    info["output"] = preview(out)
    check("returns text", isinstance(out, str) and out, out)
    check("hears 'banana'", "banana" in str(out).lower(), out)


def t_audio_input_after_user(run, check, info):
    audio, sr = speech_wav(run.tmp)
    history = [{"role": "developer", "content": run.persona},
               {"role": "user", "content": "Listen to my next message and tell me the secret word."}]
    out = run.proxy().audio_input_inference(history, audio.tobytes(), sr, "float32", audio.shape)
    info["output"] = preview(out)
    check("answers with banana", "banana" in str(out).lower(), out)


def t_function_tool(run, check, info):
    t = time.time()
    r = run.proxy().function_inference(run.msgs("What time is it right now?"), 128)
    info.update(seconds=round(time.time() - t, 2), result={k: (preview(v) if k in ("response", "result") else v) for k, v in r.items()})
    check("a tool was called", r.get("called"), r)
    check("get_the_time chosen", str(r.get("function_name", "")).endswith("get_the_time"), r.get("function_name"))
    check("status success", r.get("status") == "success", r.get("status"))
    check("spoken response non-empty", r.get("response"), r.get("response"))


def t_function_none(run, check, info):
    r = run.proxy().function_inference(run.msgs("Tell me a one-sentence joke about cats."), 128)
    info["result"] = {k: preview(v) for k, v in r.items()}
    check("no tool called", not r.get("called"), r)
    check("direct reply non-empty", r.get("response"), r.get("response"))
    check("reply is prose, not router JSON", not str(r.get("response", "")).lstrip().startswith("{"), r.get("response"))


def multi_message(m):
    """multi_inference returns the message dict after a tool call, and {"choices": [...]} when no tool applies."""
    if isinstance(m, dict) and "choices" in m:
        return m["choices"][0]["message"]
    return m if isinstance(m, dict) else {}


def t_multi_list(run, check, info):
    m = run.proxy().multi_inference(run.msgs("What time is it?"), 128)
    info["result"] = preview(m)
    check("returns a message with content", multi_message(m).get("content"), m)


def t_multi_str(run, check, info):
    m = run.proxy().multi_inference("Tell me a fun fact about otters in one sentence.", 128)
    info["result"] = preview(m)
    text = (multi_message(m).get("content") or "").strip()
    check("plain string input works", text, m)
    check("reply is prose, not router JSON", not text.startswith("{"), text)


def t_multi_envelope(run, check, info):
    m = run.proxy().multi_inference({"messages": run.msgs("What time is it?")}, 128)
    info["result"] = preview(m)
    check("envelope dict input works", multi_message(m).get("content"), m)


def t_long_history(run, check, info):
    px = run.proxy()
    filler = ("This is a long filler sentence about nothing in particular that exists to use up tokens. " * 12).strip()
    msgs = [{"role": "developer", "content": run.persona}]
    for i in range(40):
        msgs += [{"role": "user", "content": f"Turn {i}: {filler}"}, {"role": "assistant", "content": f"Noted {i}. {filler}"}]
    msgs.append({"role": "user", "content": "What is 2 plus 2? Number only."})
    tel = px.get_token_telemetry(msgs, 64)
    info["telemetry"] = tel
    check("old turns dropped to fit", tel["messages_dropped"] > 0, tel)
    check("prompt fits the context", tel["total_prompt_tokens"] + tel["safe_max_new_tokens"] <= tel["n_ctx"], tel)
    out = px.inference(msgs, 64)
    info["output"] = preview(out)
    check("answers 4 without overflowing", has_number(out, 4), out)


def t_vision_pruning(run, check, info):
    px = run.proxy()
    img = "data:image/png;base64," + base64.b64encode(shapes_image("PNG")).decode()
    now = time.time()
    msgs = [{"role": "developer", "content": "You are a camera assistant."}]
    for i in range(5):
        msgs += [{"role": "user", "content": [{"type": "text", "text": f"frame {i}"}, {"type": "image_url", "image_url": {"url": img}}],
                  "_timestamp": now - (5 - i) * 5},
                 {"role": "assistant", "content": f"Seen frame {i}."}]
    msgs.append({"role": "user", "content": [{"type": "text", "text": "What colour is the circle?"},
                                              {"type": "image_url", "image_url": {"url": img}}], "_timestamp": now})
    pruned = px.prune_ephemeral_vision_frames(msgs)
    n_imgs = sum(1 for m in pruned if isinstance(m.get("content"), list)
                 for p in m["content"] if isinstance(p, dict) and p.get("type") == "image_url")
    info["images_after_pruning"] = n_imgs
    check("history frames capped (<= 3 + current)", n_imgs <= 4, n_imgs)
    out = px.inference(msgs, 48)
    info["output"] = preview(out)
    check("answers with the history of frames", "red" in out.lower(), out)


def t_concurrency(run, check, info):
    outs, errs = {}, {}

    def worker(i):
        try:
            outs[i] = run.proxy().inference(run.msgs(f"What is {i} plus {i}? Number only."), 16)
        except Exception as e:
            errs[i] = f"{type(e).__name__}: {e}"

    t = time.time()
    ths = [threading.Thread(target=worker, args=(i,)) for i in (2, 3, 4)]
    [th.start() for th in ths]
    [th.join() for th in ths]
    info.update(seconds=round(time.time() - t, 2), outputs=outs, errors=errs)
    check("three parallel calls succeed", not errs and len(outs) == 3, errs)
    check("answers correct", all(has_number(outs.get(i, ""), 2 * i) for i in (2, 3, 4)), outs)


def t_slot_map(run, check, info):
    """The documented example slot_map {chat:0, router:1, vision:2, emote:3} on this server."""
    total = requests.get(run.llama_url + "/props", timeout=10).json().get("total_slots", 1)
    body = {"messages": [{"role": "user", "content": "Say hi."}], "max_tokens": 8, "id_slot": 3}
    r = requests.post(run.llama_url + "/v1/chat/completions", json=body, timeout=120)
    info.update(total_slots=total, status=r.status_code, body=preview(r.text, 200))
    check(f"id_slot 3 on a {total}-slot server works", r.status_code == 200, f"HTTP {r.status_code}: {r.text[:200]}")


# --------------------------------------------------------------------------- conversation service
# custom_libs/conversation, registered by gemma-server.start as PYRO:conversation in the same daemon.

def conv(run):
    p = Pyro5.api.Proxy(run.uri.replace(run.uri.split(":")[1].split("@")[0], "conversation", 1))
    p._pyroTimeout = 900
    return p


def say(run, sid, text, **opts):
    t = time.time()
    events = list(conv(run).submit_text(sid, text, "Andy", opts or None))
    end = events[-1]
    return end, events, time.time() - t


def t_conv_open(run, check, info):
    c = conv(run)
    a = c.open_session("default", "harness")
    b = c.open_session("default", "harness")
    other = c.open_session("default", "harness-2")
    run.sid = a["session_id"]
    info.update(first=a, again=b)
    check("new session", not a["resumed"])
    check("same device resumes the same session (D1)", b["resumed"] and b["session_id"] == a["session_id"])
    check("another device gets its own session", other["session_id"] != a["session_id"])
    c.close_session(other["session_id"])


def t_conv_memory(run, check, info):
    end1, _, s1 = say(run, run.sid, "Hi! My name is Andy and my favourite colour is teal.")
    end2, ev, s2 = say(run, run.sid, "What is my favourite colour? Answer in a few words.")
    info.update(reply1=preview(end1.get("text")), reply2=preview(end2.get("text")), seconds=[round(s1, 2), round(s2, 2)],
                sentences=sum(e["type"] == "sentence" for e in ev))
    check("turns commit", end1["type"] == end2["type"] == "turn_committed", end2)
    check("remembers the earlier turn (teal)", "teal" in end2.get("text", "").lower(), end2.get("text"))


def t_conv_system_event(run, check, info):
    c = conv(run)
    c.add_event(run.sid, "NOTICE", "SYSTEM", "system", "The front door just opened.")
    end, _, secs = say(run, run.sid, "Did anything just happen in the house? One sentence.")
    info.update(reply=preview(end.get("text")), seconds=round(secs, 2))
    check("aware of the system event (door)", "door" in end.get("text", "").lower(), end.get("text"))


def t_conv_video(run, check, info):
    c = conv(run)
    out = c.submit_video(run.sid, mjpeg_clip(), {})      # no face in the clip, so face ID lists nobody
    info["perception"] = preview((out.get("entry") or {}).get("text"))
    check("perception entry written", out.get("entry") and out["entry"]["kind"] == "PERCEPTION", out)
    end, _, _ = say(run, run.sid, "What did the camera just show? One sentence.")
    info["reply"] = preview(end.get("text"))
    low = end.get("text", "").lower()
    check("the next turn knows what the camera saw", "red" in low or "ball" in low or "circle" in low, end.get("text"))


def t_conv_document(run, check, info):
    c = conv(run)
    out = c.submit_document(run.sid, "house-notes.txt", "The guest wifi password is ORANGE-12.")
    check("document accepted into the Context Bank", out["accepted"], out)
    end, _, _ = say(run, run.sid, "What is the guest wifi password from my notes? Reply with the password only.")
    info["reply"] = preview(end.get("text"))
    check("answers from the document", any(w in end.get("text", "").upper() for w in ("ORANGE-12", "ORANGE 12", "ORANGE-TWELVE")), end.get("text"))
    run.proxy().clear_context_bank()


def t_conv_tool(run, check, info):
    out = conv(run).submit_tool_request(run.sid, "What time is it right now?")
    kinds = [e["kind"] for e in out["entries"]]
    info.update(kinds=kinds, response=preview(out["response"]))
    check("tool call and result recorded", "TOOL_CALL" in kinds and "TOOL_RESULT" in kinds, kinds)
    check("spoken response", out["response"].strip(), out)


def t_conv_interrupt(run, check, info):
    c = conv(run)
    it = c.submit_text(run.sid, "Count slowly from one to sixty in words, one number per sentence.", "Andy")
    turn_id, spoken = None, ""
    for e in it:
        if e["type"] == "turn_started":
            turn_id = e["turn_id"]
        if e["type"] == "sentence":
            spoken = e["text"]
            break
    t = time.time()
    entry = c.interrupt(run.sid, turn_id, spoken)["entry"]
    rest = list(it)
    info.update(spoken=spoken, status=entry["status"], tail=[e["type"] for e in rest])
    check("reply kept as INTERRUPTED with only the spoken text", entry["status"] == "INTERRUPTED" and entry["text"] == spoken.strip(), entry)
    end, _, secs = say(run, run.sid, "Sorry to cut you off. Just say OK.")
    info["next_turn_s"] = round(secs, 2)
    check("the next turn starts at once (generation stopped)", end["type"] == "turn_committed" and time.time() - t < 20, secs)


def t_conv_condense(run, check, info):
    filler = "Please keep every answer polite, short and clear, and avoid jargon whenever you can. " * 260
    big = f"{filler}\nIMPORTANT: the code word for today is PELICAN.\n{filler}\nWhat is the code word for today? Reply with the code word only."
    end, _, secs = say(run, run.sid, big)
    hist = conv(run).get_history(run.sid, 0, 500)
    utt = [h for h in hist if h["kind"] == "UTTERANCE"][-1]
    info.update(reply=preview(end.get("text")), seconds=round(secs, 1), condensed=utt["meta"].get("condensed"))
    check("oversized message was condensed for the prompt", utt["meta"].get("condensed"), utt["meta"])
    check("history keeps the original text", utt["text"] == big.strip())
    check("the answer survives condensing (PELICAN)", "PELICAN" in end.get("text", "").upper(), end.get("text"))


def t_conv_history(run, check, info):
    c = conv(run)
    st = c.get_session_status(run.sid)
    hist = c.get_history(run.sid, 0, 500)
    seqs = [h["seq"] for h in hist]
    kinds = sorted({h["kind"] for h in hist})
    info.update(last_seq=st["last_seq"], kinds=kinds, telemetry=st["token_telemetry"])
    check("seq is gapless", seqs == list(range(seqs[0], seqs[0] + len(seqs))), seqs)
    check("every kind recorded", {"UTTERANCE", "REPLY", "NOTICE", "PERCEPTION", "DOCUMENT", "TOOL_CALL", "TOOL_RESULT"} <= set(kinds), kinds)
    check("no reply left pending", all(h["status"] != "PENDING" for h in hist))
    c.close_session(run.sid)


CASES = [
    Case("server: props, slots, modalities", "setup", t_server_props),
    Case("count_text_tokens / configure_token_budget", "budget", t_budget_and_tokens),
    Case("context bank add/reject/use/remove", "budget", t_context_bank),
    Case("get_token_telemetry", "budget", t_telemetry),
    Case("inference", "text", t_inference),
    Case("inference_and_get_response_object", "text", t_response_object),
    Case("emote_inference", "text", t_emote),
    Case("emote_inference stream=True", "text", t_emote_stream),
    Case("stream_inference", "stream", t_stream),
    Case("stream_sentence_inference (abbreviations)", "stream", t_sentences),
    Case("stream_dual_inference", "stream", t_dual),
    Case("image_inference PNG", "image", t_image_png),
    Case("image_inference JPEG", "image", t_image_jpeg),
    Case("image_inference garbage bytes", "image", t_image_garbage),
    Case("video_inference", "video", t_video),
    Case("video_inference swapped args", "video", t_video_swapped),
    Case("video_inference_v2", "video", t_video_v2),
    Case("video_inference_payload with history", "video", t_video_payload),
    Case("audio_inference float32 mono", "audio", t_audio_f32),
    Case("audio_inference int16 mono", "audio", t_audio_i16),
    Case("audio_inference float32 stereo (2,N)", "audio", t_audio_stereo),
    Case("audio_input_inference", "audio", t_audio_input),
    Case("audio_input_inference after a user turn", "audio", t_audio_input_after_user),
    Case("function_inference -> tool", "tools", t_function_tool),
    Case("function_inference -> no tool", "tools", t_function_none),
    Case("multi_inference list", "tools", t_multi_list),
    Case("multi_inference plain string", "tools", t_multi_str),
    Case("multi_inference envelope dict", "tools", t_multi_envelope),
    Case("long history is trimmed to fit", "budget", t_long_history),
    Case("vision frames pruned in history", "budget", t_vision_pruning),
    Case("three concurrent clients", "load", t_concurrency),
    Case("documented slot_map on this server", "config", t_slot_map),
    Case("conversation: open / resume per device", "conversation", t_conv_open),
    Case("conversation: remembers earlier turns", "conversation", t_conv_memory),
    Case("conversation: aware of a system event", "conversation", t_conv_system_event),
    Case("conversation: camera perception in history", "conversation", t_conv_video),
    Case("conversation: document via Context Bank", "conversation", t_conv_document),
    Case("conversation: tool request recorded", "conversation", t_conv_tool),
    Case("conversation: barge-in interrupt", "conversation", t_conv_interrupt),
    Case("conversation: oversized message condensed", "conversation", t_conv_condense),
    Case("conversation: timeline is complete", "conversation", t_conv_history),
]


# --------------------------------------------------------------------------- broker

def start_broker(args, tmp: Path, log_path: Path):
    cfg = tmp / "harness-config.json"
    cfg.write_text(json.dumps({**({"media_server_url": args.media_url} if args.media_url else {}),
                               "instruction_path": str(PERSONA), "llama_server_url": args.llama_url,
                               "port": args.port, "server_name": args.name,
                               "conversation_dir": str(tmp / "conversations"),
                               "conversation": {"assistant_name": "Void", "user_name": "Andy"}}))
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO / "custom_libs"), str(REPO / "ai_function_lib"), env.get("PYTHONPATH", "")])
    env["PYTHONUNBUFFERED"] = "1"
    cmd = [sys.executable, str(REPO / ("bin/gemma-dual-server.start" if args.media_url else "bin/gemma-server.start")), "-c", str(cfg), "-url", args.llama_url,
           "-mxt", "128", "-afl", str(REPO / "ai_function_lib")]
    log = open(log_path, "w")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=REPO, text=True)
    ready = threading.Event()

    def pump():
        for line in proc.stdout:
            log.write(line)
            log.flush()
            if "startup complete" in line:
                ready.set()

    threading.Thread(target=pump, daemon=True).start()
    deadline = time.time() + 300
    while not ready.is_set():
        if proc.poll() is not None:
            raise RuntimeError(f"broker exited with {proc.returncode}; see {log_path}")
        if time.time() > deadline:
            proc.kill()
            raise RuntimeError(f"broker not ready after 300 s; see {log_path}")
        time.sleep(0.5)
    return proc, f"PYRO:{args.name}@127.0.0.1:{args.port}"


def write_reports(out: Path, meta: dict, results: list):
    (out / "results.json").write_text(json.dumps({"meta": meta, "results": results}, indent=2, default=str))
    counts = {s: sum(r["status"] == s for r in results) for s in ("pass", "fail", "error")}
    lines = [f"# gemma4_server.py harness run, {meta['started']}", "",
             f"Broker: `bin/gemma-server.start` -> llama-server `{meta['llama_url']}` ({meta.get('model')}).", "",
             f"**{counts['pass']} passed, {counts['fail']} failed, {counts['error']} errors** "
             f"out of {len(results)} cases in {meta['seconds']:.0f} s.", "",
             "| Case | Result | Time | Failed checks / error |", "|---|---|---|---|"]
    for r in results:
        bad = "; ".join(f"{c['check']}: {c['detail'][:90]}" for c in r["checks"] if not c["ok"])
        lines.append(f"| {r['name']} | {r['status'].upper()} | {r['seconds']} s | "
                     f"{(r['error'] or bad).replace('|', '/')[:220]} |")
    (out / "results.md").write_text("\n".join(lines) + "\n")
    return counts


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--llama-url", default=os.environ.get("LLAMA_SERVER_URL", "http://127.0.0.1:8080"))
    ap.add_argument("--media-url", default="", help="second llama-server for media: tests bin/gemma-dual-server.start")
    ap.add_argument("--port", type=int, default=3091, help="broker Pyro5 port for the test")
    ap.add_argument("--name", default="void-harness")
    ap.add_argument("--out", default="")
    ap.add_argument("--only", default="", help="comma-separated groups or name fragments")
    args = ap.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(args.out or REPO / "research/luther/gemma4_server-harness" / stamp)
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="g4harness-"))

    requests.get(args.llama_url + "/health", timeout=10).raise_for_status()
    props = requests.get(args.llama_url + "/props", timeout=10).json()
    meta = {"started": stamp, "llama_url": args.llama_url, "model": Path(props.get("model_path", "?")).name}
    print(f"llama-server {args.llama_url}: {meta['model']}; starting the broker ...", flush=True)

    proc, uri = start_broker(args, tmp, out / "broker.log")
    print(f"broker ready: {uri}\n", flush=True)
    run = Run(uri, args.llama_url, tmp, out / "broker.log")
    run.media_url = args.media_url
    only = [s.strip().lower() for s in args.only.split(",") if s.strip()]
    t0 = time.time()
    try:
        for case in CASES:
            if only and not any(o == case.group or o in case.name.lower() for o in only):
                continue
            run.run(case)
    finally:
        meta["seconds"] = time.time() - t0
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        time.sleep(1)  # the log pump writes the last, newline-less output once the broker exits
        log = (out / "broker.log").read_text(errors="replace")
        cleared = log.count("\x1b[2J")
        run.results.append({"name": "broker console never cleared", "group": "tools",
                            "status": "fail" if cleared else "pass", "seconds": 0, "error": None,
                            "checks": [{"check": "no clear-screen codes in broker.log", "ok": not cleared,
                                        "detail": f"{cleared} screen clears (os.system('clear') in function_inference)"}],
                            "info": {}})
        print(f"[{'FAIL' if cleared else 'PASS'}] {'broker console never cleared':44s}         {cleared} clears in broker.log")
        counts = write_reports(out, meta, run.results)
    print(f"\n{counts['pass']} passed, {counts['fail']} failed, {counts['error']} errors -> {out}/results.md")
    sys.exit(0 if counts["fail"] == counts["error"] == 0 else 1)


if __name__ == "__main__":
    main()
