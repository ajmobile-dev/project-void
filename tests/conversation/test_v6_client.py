"""bin/v6_delores_ui.py, headless: the real file and Qt window (offscreen), hardware modules stubbed, a real
Pyro5 daemon with the conversation service and a fake face service."""

import importlib.util
import io
import json
import os
import re
import sys
import threading
import time
import types
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
import Pyro5.api
from conftest import REPO, FakeGateway, text_of
from PIL import Image

pytest.importorskip("PyQt6")

from conversation.model import SessionConfig
from conversation.registry import SessionRegistry
from conversation.service import ConversationService
from conversation.store import InMemoryConversationStore


def jpeg(c=0):
    b = io.BytesIO()
    Image.new("RGB", (16, 16), (c, 0, 0)).save(b, "JPEG")
    return b.getvalue()


@Pyro5.api.expose
class FakeFace:
    def __init__(self):
        self.pushed, self.done = [], threading.Event()

    def start_session(self, emotion="neutral", prebuffer_seconds=0.4):
        self.done.clear()
        return "face-1"

    def push_audio_chunk(self, session_id, data, sample_rate=24000, is_last=False):
        self.pushed.append(len(data))
        if is_last:
            self.done.set()
        return True

    def stream_session_frames(self, session_id, batch_size=1):
        self.done.wait(10)
        for i in range(3):
            yield (jpeg(i), b"\x00" * 640, i)

    def abort_session(self, session_id):
        self.done.set()


@Pyro5.api.expose
class FakeGemma:
    def __init__(self):
        self.removed = []

    def remove_from_context_bank(self, name):
        self.removed.append(name)
        return True


class FakeOut:
    def __init__(self, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def write(self, x): pass
    def start(self): pass
    def stop(self): pass
    def abort(self): pass
    def close(self): pass
    latency = 0.0


@pytest.fixture(scope="module")
def v6(tmp_path_factory):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    tmp = tmp_path_factory.mktemp("v6")
    before = Pyro5.api.config.SERIALIZER
    Pyro5.api.config.SERIALIZER = "marshal"
    gateway, face, gemma = FakeGateway(), FakeFace(), FakeGemma()
    reg = SessionRegistry(InMemoryConversationStore(), gateway, lambda p, c: SessionConfig())
    daemon = Pyro5.api.Daemon(host="127.0.0.1", port=0)
    gemma_uri = str(daemon.register(gemma, objectId="void"))
    daemon.register(ConversationService(reg), objectId="conversation")
    face_uri = str(daemon.register(face, objectId="face"))
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    persona = tmp / "persona.json"
    persona.write_text((REPO / "configs/personas/core-persona-1.json").read_text())

    def mod(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        return m

    import numpy as np

    class TTS:
        sample_rate = 24000
        spoken, wait = [], None
        def stream_audio(self, texts, voice="alba", **k):
            out = list(texts); self.spoken.append(out); return " ".join(out)
        def stream(self, texts, voice, **k):
            for t in texts:
                self.spoken.append(t); yield np.zeros(2400, "float32")
                if self.wait: self.wait.wait(5)     # a voice that is still speaking

    class Face:
        def _match_face(self, emb, threshold=0.45):
            return ("Andy", (0, 255, 0)) if emb else ("Unknown", (0, 0, 255))
        def label_img_bytes(self, img):
            self._match_face(True); self._match_face(False); return img

    class Filter:
        def __init__(self, **k): pass
        told = []
        def should_discard_stt(self, t): return "echo" in t
        def register_tts_output(self, t): self.told.append(t)

    muted = []
    import re as _re
    stubs = {
        "_audio": mod("_audio", mute=lambda x: muted.append(x), is_mic_muted=lambda: False, add_echo=lambda a, *k, **kw: a),
        "_face_utils_v2": mod("_face_utils_v2", FaceIDService=Face),
        "_webcam_utils": mod("_webcam_utils", stream=lambda i: iter(())),
        "sounddevice": mod("sounddevice", OutputStream=FakeOut),
        "speech2textListener": mod("speech2textListener", AudioData=object, SentenceIsolatedTranscriber=object,
                                   TranscriptionEndpoint=type("TE", (), {"register": classmethod(lambda c, x: x)})),
        "webcam_discovery": mod("webcam_discovery", get_webcams=lambda: []),
        "sound_system": mod("sound_system", Speakers=type("S", (), {})),
        "tts_server": mod("tts_server", TTSServer=TTS),
        "inference_utils": mod("inference_utils", json=json, time=time, threading=threading, Path=Path, re=_re, os=os,
                               signal=__import__("signal"), clear_console=lambda: None, print_blue=print, print_cyan=print,
                               in_red=str, AudioEchoFilter=Filter, remove_punctuations=lambda t: _re.sub(r"[^\w\s]", "", t),
                               get_llm_readable_timestamp_cleaned=lambda: "now", system_instruction=lambda s: [s],
                               extract_pdf_text=lambda p: "PDF BODY " * 30, user_message=lambda t: {"role": "user", "content": t},
                               # the old globals still exist for v5; v6 must not touch them
                               chat=None, add_chat_entry=None, add_vision_entry=None),
    }
    saved = {k: sys.modules.get(k) for k in stubs}
    sys.modules.update(stubs)
    argv = sys.argv
    sys.argv = ["v6", "-user", "Andy", "-v", "alba", "-u", gemma_uri, "-f", face_uri, "-i", str(persona), "-cid", "pytest-v6"]
    loader = SourceFileLoader("v6_ui", str(REPO / "bin/v6_delores_ui.py"))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("v6_ui", loader))
    loader.exec_module(m)
    sys.argv = argv
    qt = m.QApplication.instance() or m.QApplication([])
    win = m.UIModelClient(str(persona), gemma_uri)
    yield types.SimpleNamespace(m=m, win=win, qt=qt, g=gateway, face=face, gemma=gemma, persona=persona, muted=muted, tts=TTS,
                                filter=Filter)
    win.window_is_open = False
    daemon.shutdown()
    Pyro5.api.config.SERIALIZER = before
    for k, old in saved.items():
        sys.modules.pop(k, None)
        if old is not None:
            sys.modules[k] = old


def pane(v6):
    for _ in range(5):
        v6.qt.processEvents()
    return v6.win.chat_edit.toPlainText()


def wait(cond, t=8):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_voice_turn_through_tts(v6):
    v6.m.face_enabled = False
    v6.win.process("My name is ANDY", None)
    v6.win.process("What is my name?", None)
    assert v6.tts.spoken[-2:] == ["Hello there.", "How are you today?"]
    joined = "\n".join(text_of(x) for x in v6.g.last()["messages"])
    assert "my name is andy" in joined and "what is my name?" in joined and "Hello there." in joined
    assert "Joziah" not in joined
    assert "what is my name?" in pane(v6) and "Hello there." in pane(v6)
    assert v6.muted[-1] is False and not v6.m.turn_lock.locked()


def test_voice_turn_through_the_avatar(v6):
    v6.m.face_enabled = True
    v6.win.process("Say hi with a face", None)
    assert v6.face.done.is_set() and v6.face.pushed
    last = v6.m.conversation.history()[-1]
    assert last["kind"] == "REPLY" and last["status"] == "COMMITTED" and last["text"] == "Hello there. How are you today?"
    v6.m.face_enabled = False


@pytest.mark.parametrize("face_args, enabled", [([], False), (["-f", ""], False), (["-f", "PYRO:face@h:1"], True)])
def test_face_host_is_optional(v6, monkeypatch, face_args, enabled):
    source = (REPO / "bin/v6_delores_ui.py").read_text()
    end = source.index("sys.exit(1)") + len("sys.exit(1)")      # only the argument block at the top
    monkeypatch.setattr(sys, "argv", ["v6", "-u", "PYRO:void@h:1", "-i", "persona.json", *face_args])
    scope = {}
    exec(compile(source[:end], "v6_args", "exec"), scope)
    assert scope["face_enabled"] is enabled


def test_no_face_turn_never_touches_the_face_host_and_the_panel_is_blank(v6, monkeypatch):
    monkeypatch.setattr(v6.m, "face_enabled", False)
    monkeypatch.setattr(v6.m.args, "face_pyro_host", None)      # any use of it would raise
    v6.face.pushed.clear()
    v6.win.process("Are you there without a face?", None)
    assert v6.tts.spoken[-2:] == ["Hello there.", "How are you today?"] and not v6.face.pushed
    assert "Are you there without a face?".lower() in pane(v6) and "failed]" not in pane(v6)

    def shot():
        panel = v6.win.avatar_viewport
        monkeypatch.setattr(panel, "pixmap", None)
        return panel.grab().toImage()
    blank = shot()
    monkeypatch.setattr(v6.m, "face_enabled", True)
    assert shot() != blank                                      # the standby text is only for a face host


def test_the_reply_appears_sentence_by_sentence_and_the_echo_filter_knows_it(v6):
    v6.m.face_enabled = False
    v6.filter.told.clear()
    v6.win.process("say something", None)
    assert v6.filter.told == ["Hello there.", "How are you today?"]


@pytest.fixture()
def barge(v6, monkeypatch):
    """v6 with barge-in on, and a detector that only does what a test tells it."""
    v6.m.face_enabled = False
    b = v6.m.BargeIn(v6.win.player, v6.m.conversation.interrupt, notify=lambda t: v6.win.update_text("system", t),
                     is_speech=lambda pcm: True)
    monkeypatch.setattr(v6.win, "barge", b)
    v6.muted.clear()
    yield b
    v6.tts.wait = None


def talking(v6, text="tell me a story"):
    """A reply that is being spoken, in a thread as the transcriber does it."""
    v6.tts.wait = threading.Event()
    t = threading.Thread(target=v6.win.process, args=(text, None), daemon=True)
    t.start()
    assert wait(lambda: v6.win.player.speaking and any(p.written for p in v6.win.player._parts))
    return t


def newest_reply(v6):
    return [e for e in v6.m.conversation.history() if e["kind"] == "REPLY"][-1]


def test_barge_in_stops_the_voice_and_the_broker_keeps_what_was_spoken(v6, barge):
    t = talking(v6)
    barge._on_stop()                                            # what the detector calls
    t.join(5)
    assert not t.is_alive() and not v6.m.turn_lock.locked()
    r = newest_reply(v6)
    assert r["status"] == "INTERRUPTED" and "today?" not in r["text"] and r["meta"]["unspoken"].endswith("today?")
    assert r["meta"]["was_revisited"] is False and "[interrupted]" not in pane(v6)
    assert v6.muted == []                                       # the microphone was never touched


def test_the_detector_hears_the_microphone(v6, barge):
    import numpy as np
    t = talking(v6)
    loud = (np.random.default_rng(1).normal(size=(1600, 1)) * 0.1).astype("float32")
    for _ in range(4):
        barge.feed(loud)
    t.join(5)
    assert not t.is_alive() and newest_reply(v6)["status"] == "INTERRUPTED"


def test_stop_is_not_answered(v6, barge):
    t = talking(v6)
    before = len(v6.g.requests)
    v6.win.process("Stop.", None)
    t.join(5)
    assert not t.is_alive() and len(v6.g.requests) == before and "stop." in pane(v6).lower()


def test_talking_over_it_with_a_question_stops_it_and_is_answered(v6, barge):
    t = talking(v6)
    v6.tts.wait, old = None, v6.tts.wait
    v6.win.process("what about tomorrow?", None)
    t.join(5)
    replies = [e for e in v6.m.conversation.history() if e["kind"] == "REPLY"][-2:]
    assert [r["status"] for r in replies] == ["INTERRUPTED", "COMMITTED"]
    assert "what about tomorrow?" in "\n".join(text_of(m) for m in v6.g.last()["messages"])


def test_its_own_echo_does_not_stop_it(v6, barge):
    t = talking(v6)
    echo = threading.Thread(target=v6.win.process, args=("an echo of itself", None), daemon=True)
    echo.start()
    time.sleep(0.3)
    assert v6.win.player.speaking
    v6.tts.wait.set()
    t.join(5)
    echo.join(5)


def test_without_barge_in_the_microphone_is_muted_as_before(v6, monkeypatch):
    v6.m.face_enabled = False
    monkeypatch.setattr(v6.win, "barge", None)
    v6.muted.clear()
    v6.win.process("hello", None)
    assert v6.muted == [True, False]


def test_when_barge_in_turned_itself_off_the_microphone_is_muted_again(v6, barge):
    barge.enabled = False
    v6.win.process("hello", None)
    assert v6.muted == [True, False]


@pytest.mark.parametrize("on", [True, False])
def test_pause_listening_stays_muted(v6, barge, monkeypatch, on):
    if not on:
        monkeypatch.setattr(v6.win, "barge", None)
    v6.win.process("pause listening", None)
    assert v6.muted[-1] is True


def test_the_face_keeps_the_old_muting(v6, barge):
    v6.m.face_enabled = True
    v6.win.barge = None
    v6.win.process("Say hi with a face", None)
    v6.m.face_enabled = False
    assert v6.muted == [True, False]


@pytest.mark.parametrize("flag, same, want", [("on", False, True), ("off", True, False), ("auto", True, True), ("auto", False, False)])
def test_when_it_is_used(v6, monkeypatch, flag, same, want):
    monkeypatch.setattr(v6.m.args, "barge_in", flag)
    monkeypatch.setattr(v6.m, "cancels_its_own_echo", lambda a, b: same)

    class Pulse:
        def __init__(self, n): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def server_info(self): return types.SimpleNamespace(default_source_name="a", default_sink_name="b")
    monkeypatch.setitem(sys.modules, "pulsectl", types.SimpleNamespace(Pulse=Pulse))
    assert v6.m.use_barge_in() is want


def test_auto_is_off_when_the_devices_are_unknown(v6, monkeypatch):
    monkeypatch.setattr(v6.m.args, "barge_in", "auto")
    monkeypatch.setitem(sys.modules, "pulsectl", None)
    assert v6.m.use_barge_in() is False


def test_slider_saves_the_file_and_the_model_knows_before_it_answers(v6):
    v6.win._on_slider_changed("openness", 7)
    assert json.loads(v6.persona.read_text())["personality"]["adopt"]["traits"]["openness"] == 7     # realtime
    assert not Path(str(v6.persona) + ".tmp").exists()
    v6.win.process("how do you feel now", None)
    msgs = v6.g.last()["messages"]
    assert '"openness": 7' in msgs[0]["content"] and '"openness": 100' not in msgs[0]["content"]
    assert re.search(r'openness \d+ -> 7', text_of(msgs[-1]))


def test_echo_is_ignored(v6):
    n = len(v6.m.conversation.history())
    v6.win.process("this is an echo", None)
    assert len(v6.m.conversation.history()) == n


def test_camera_clip_becomes_perception_with_names(v6):
    frames = [jpeg(i) for i in range(4)]

    def stream(i):
        yield from frames
    v6.m.stream = stream
    v6.win.build_mjpeg = lambda frame, duration=5.0: b"".join(frames) if frame == frames[-1] else None
    v6.win.stream_active_index, v6.win.stream_paused = 0, False
    v6.win._camera_stream_worker(0)
    assert wait(lambda: any(h["kind"] == "PERCEPTION" for h in v6.m.conversation.history()))
    e = [h for h in v6.m.conversation.history() if h["kind"] == "PERCEPTION"][-1]
    assert e["modality"] == "VIDEO" and e["meta"]["scene"] == {"present": ["Andy"]}
    assert "[scene] present: Andy" in text_of(v6.g.last("complete")["messages"][-1])


def test_dropped_image_and_pdf(v6, tmp_path):
    img, pdf = tmp_path / "p.bmp", tmp_path / "r.pdf"
    Image.new("RGB", (20, 20), "blue").save(img)
    import fitz
    d = fitz.open()
    d.new_page().insert_text((72, 72), "The launch code is ZEBRA-7. " * 3)
    d.save(str(pdf))
    v6.win._on_files_dropped([str(img)])
    assert wait(lambda: any(h["modality"] == "IMAGE" for h in v6.m.conversation.history()))
    v6.win._on_files_dropped([str(pdf)])
    assert wait(lambda: any(h["kind"] == "DOCUMENT" for h in v6.m.conversation.history()))
    summary = lambda: [h["text"] for h in v6.m.conversation.history() if h["kind"] == "PERCEPTION" and h["modality"] == "DOCUMENT"]  # noqa: E731
    assert wait(lambda: any("Summary of r.pdf" in s for s in summary()))         # kept for when it is asked about
    assert "Summary of r.pdf" not in pane(v6)
    v6.win._remove_doc(str(pdf))
    assert wait(lambda: v6.gemma.removed == ["r.pdf"])


def test_a_dropped_document_gets_a_line_at_once_and_only_on_screen(v6, tmp_path, monkeypatch):
    real, before = v6.m.conversation.document, pane(v6)

    def slow(*a, **k):
        time.sleep(1)
        return real(*a, **k)
    monkeypatch.setattr(v6.m.conversation, "document", slow)
    shown = []
    for n in ("one.txt", "two.txt", "three.txt"):
        (tmp_path / n).write_text("hello " * 20)
        v6.win._on_files_dropped([str(tmp_path / n)])
        began, start = time.monotonic(), pane(v6)
        assert wait(lambda: len(v6.win.drop_lines.recent) > len(shown) and pane(v6) != before)
        assert time.monotonic() - began < 0.5, start
        shown, before = list(v6.win.drop_lines.recent), pane(v6)
        assert wait(lambda n=n: any(h["meta"].get("filename") == n and h["kind"] == "PERCEPTION" for h in v6.m.conversation.history()))
    assert len(set(shown)) == len(shown) >= 3
    spoken = lambda: [s for s in v6.tts.spoken if isinstance(s, str)]        # noqa: E731
    assert wait(lambda: len(spoken()) >= 3 and not v6.m.turn_lock.locked())
    assert v6.filter.told[-3:] == spoken()[-3:] and not any("*" in s for s in spoken()[-3:])
    stored = " ".join(h["text"] for h in v6.m.conversation.history())
    assert not any(line in stored for line in shown if "{" not in line)
    for n in ("one.txt", "two.txt", "three.txt"):
        v6.win._remove_doc(str(tmp_path / n))


def test_a_line_waits_for_a_reply_and_talking_over_it_leaves_the_reply_alone(v6, monkeypatch):
    told = []
    monkeypatch.setattr(v6.m.conversation, "interrupt", lambda s="": told.append(s))
    v6.m.turn_lock.acquire()                                        # a reply in progress
    n = len(v6.tts.spoken)
    t = threading.Thread(target=v6.win._speak_line, args=("*yawn* Really?",), daemon=True)
    t.start()
    time.sleep(0.2)
    assert len(v6.tts.spoken) == n
    v6.tts.wait = threading.Event()
    try:
        v6.m.turn_lock.release()
        assert wait(lambda: v6.win.player.speaking and len(v6.tts.spoken) > n)
        v6.win.player.stop()
    finally:
        v6.tts.wait.set()
        v6.tts.wait = None
    t.join(5)
    assert not t.is_alive() and v6.tts.spoken[-1] == "yawn Really?" and told == [] and not v6.m.turn_lock.locked()


def test_a_file_too_big_is_said_by_the_voice_not_the_system(v6, tmp_path, monkeypatch):
    monkeypatch.setattr(v6.m.conversation, "document", lambda *a, **k: {
        "accepted": False, "remembered": True, "message": "huge.txt is too big to read at once"})
    (tmp_path / "huge.txt").write_text("x" * 5000)
    n = len(v6.tts.spoken)
    v6.win._on_files_dropped([str(tmp_path / "huge.txt")])
    assert wait(lambda: len(v6.tts.spoken) >= n + 2 and not v6.m.turn_lock.locked())
    assert "too big to read at once" not in pane(v6)
    monkeypatch.setattr(v6.m.conversation, "document", lambda *a, **k: {"accepted": False, "message": "no room left"})
    (tmp_path / "no.txt").write_text("x")
    v6.win._on_files_dropped([str(tmp_path / "no.txt")])
    assert wait(lambda: "no room left" in pane(v6)) and wait(lambda: not v6.m.turn_lock.locked())


def test_a_picture_without_an_extension_is_teased_and_its_description_kept(v6, tmp_path):
    pic = tmp_path / "mystery"
    Image.new("RGB", (20, 20), "red").save(pic, "PNG")
    images = lambda: [h for h in v6.m.conversation.history() if h["modality"] == "IMAGE" and h["kind"] == "PERCEPTION"]     # noqa: E731
    n, spoken = len(images()), len(v6.tts.spoken)
    v6.win._on_files_dropped([str(pic)])
    assert wait(lambda: len(images()) == n + 1 and len(v6.tts.spoken) > spoken and not v6.m.turn_lock.locked())
    assert v6.win.drop_lines.recent[-1] in json.loads((REPO / "documents/drop_lines.json").read_text())["nameless"]
    assert "shared an image" not in pane(v6)


def test_any_text_file_is_sent_and_others_are_refused_out_loud(v6, tmp_path):
    spec, blob, word = tmp_path / "thinkpad.spec", tmp_path / "x.bin", tmp_path / "n.docx"
    spec.write_text("CPU: i7-6700HQ\nGPU: Quadro M600M\n")
    blob.write_bytes(b"\x00\x01" * 500)
    import docx
    d = docx.Document()
    d.add_paragraph("The word file says hello.")
    d.save(str(word))
    v6.win._on_files_dropped([str(spec), str(blob), str(word)])
    docs = lambda: [h["meta"].get("filename") for h in v6.m.conversation.history() if h["kind"] == "DOCUMENT"]     # noqa: E731
    assert wait(lambda: {"thinkpad.spec", "n.docx"} <= set(docs())) and "x.bin" not in docs()
    assert wait(lambda: "x.bin: no readable text" in pane(v6))
    v6.gemma.removed.clear()
    v6.win._remove_doc(str(spec))
    assert wait(lambda: v6.gemma.removed == ["thinkpad.spec"])


def test_chat_pane_is_restored_on_start(v6):
    win = v6.m.UIModelClient(str(v6.persona), v6.win.pyro_host)
    ok = wait(lambda: (v6.qt.processEvents() or "my name is andy" in win.chat_edit.toPlainText()))
    win.window_is_open = False
    assert ok


def test_broker_error_is_shown(v6):
    v6.g.mode = "error"
    with pytest.raises(RuntimeError):
        v6.win.process("this fails", None)
    v6.g.mode = "ok"
    assert "[reply failed]" in pane(v6) and not v6.m.turn_lock.locked() and v6.muted[-1] is False


def test_erase_chat_history(v6):
    v6.win.process("Erase chat history!", None)
    assert v6.m.conversation.history() == []
