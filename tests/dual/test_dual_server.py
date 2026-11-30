"""Gemma4DualServer and DualGateway against two fake llama-servers that record every request. The text one
refuses media with HTTP 500, as the real 26B without its projector does."""

import base64
import io
import json
import inspect
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy
import pytest
import Pyro5.api
import Pyro5.server
from PIL import Image

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "custom_libs"))


class FakeLlama:
    def __init__(self, modalities, n_ctx, reply, port=0):
        self.requests, self.reply, fake = [], reply, self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def do_GET(self):
                if self.path == "/health": return self._send(200, {"status": "ok"})
                if self.path == "/props":
                    return self._send(200, {"model_path": "/m/fake.gguf", "total_slots": 1, "modalities": modalities,
                                            "default_generation_settings": {"n_ctx": n_ctx}})
                self._send(200, [])
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/tokenize": return self._send(200, {"tokens": [0] * max(1, len(body["content"]) // 4)})
                fake.requests.append(body)
                kinds = {p.get("type") for m in body["messages"] if isinstance(m["content"], list) for p in m["content"]}
                if ("image_url" in kinds and not modalities["vision"]) or ("input_audio" in kinds and not modalities["audio"]):
                    return self._send(500, {"error": {"message": "image input is not supported"}})
                text = fake.reply(body, kinds)
                if body.get("stream"):
                    self.send_response(200); self.end_headers()
                    for w in text.split(" "):
                        self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": w + " "}}]}).encode() + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n"); return
                self._send(200, {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}], "usage": {}})

        self.http = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def stop(self):
        self.http.shutdown(); self.http.server_close()

    def text(self):
        return json.dumps(self.requests)


def senses_reply(body, kinds):
    return "the secret word is banana" if "input_audio" in kinds else "A red circle." if "image_url" in kinds else "senses text"


@pytest.fixture(scope="session")
def mod(tmp_path_factory):
    argv, sys.argv = sys.argv, ["x", "-c", "/dev/null", "-afl", str(tmp_path_factory.mktemp("afl"))]
    import gemma4_DualServer as m
    sys.argv = argv
    return m


@pytest.fixture
def pair(mod):
    brain = FakeLlama({"vision": False, "audio": False}, 65536, lambda b, k: "brain says hi.")
    senses = FakeLlama({"vision": True, "audio": True}, 32768, senses_reply)
    s = mod.Gemma4DualServer(server_url=brain.url, media_url=senses.url, media_startup_timeout=5)
    yield s, brain, senses
    brain.stop(); senses.stop()


def jpeg(c=0):
    b = io.BytesIO(); Image.new("RGB", (16, 16), (c, 0, 0)).save(b, "JPEG"); return b.getvalue()


def img(c=0):
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg(c)).decode()}}


AUDIO = numpy.zeros(1600, "float32")
A = (AUDIO.tobytes(), 16000, "float32", AUDIO.shape)


def test_interface_is_identical(mod):
    from gemma4_server import Gemma4Server
    e = lambda c: Pyro5.server._get_exposed_members(c, only_exposed=True)["methods"]
    assert e(mod.Gemma4DualServer) == e(Gemma4Server)
    for n in e(Gemma4Server):
        assert str(inspect.signature(getattr(mod.Gemma4DualServer, n))) == str(inspect.signature(getattr(Gemma4Server, n))), n


def test_text_goes_only_to_the_brain(pair):
    s, brain, senses = pair
    assert s.inference([{"role": "user", "content": "hi"}], 20) == "brain says hi."
    assert list(s.stream_sentence_inference([{"role": "user", "content": "hi"}], 20)) == ["brain says hi."]
    assert len(brain.requests) == 2 and senses.requests == []
    assert s.supports_vision and s.supports_audio and s.get_effective_n_ctx() == 65536


def test_media_endpoints_go_to_the_senses(pair):
    s, brain, senses = pair
    for r in (s.image_inference("What?", jpeg()), s.video_inference("What?", jpeg(1) + jpeg(2)), s.video_inference_v2("What?", jpeg(1))):
        assert r["choices"][0]["message"]["content"] == "A red circle."
    assert s.audio_inference("Transcribe.", *A)["choices"][0]["message"]["content"] == "the secret word is banana"
    parts = senses.requests[-1]["messages"][-1]["content"]
    assert [p["type"] for p in parts] == ["text", "input_audio"]                # text first
    assert brain.requests == []


def test_spoken_input_is_heard_then_answered_by_the_brain(pair):
    s, brain, senses = pair
    full = s.audio_input_inference([{"role": "developer", "content": "persona"}], *A, return_full_response=True)
    assert full["choices"][0]["message"]["content"] == "brain says hi."
    assert s.audio_input_inference([], *A) == "brain says hi."
    assert "secret word is banana" in brain.text() and "input_audio" not in brain.text()
    assert len(senses.requests) == 1                                              # second time from the cache


def test_spoken_input_direct(mod, pair):
    s, brain, senses = pair
    s.spoken_input = "direct"
    assert s.audio_input_inference([{"role": "developer", "content": "persona"}], *A) == "the secret word is banana"
    assert brain.requests == []
    with pytest.raises(ValueError):
        mod.Gemma4DualServer(server_url=brain.url, media_url=senses.url, spoken_input="nope")


def test_images_and_sounds_in_chat_become_text(pair):
    s, brain, senses = pair
    msgs = [{"role": "user", "content": [{"type": "text", "text": "look"}, img(1), img(2)]}, {"role": "assistant", "content": "ok"},
            {"role": "user", "content": [{"type": "text", "text": "and this?"}, img(3),
                                         {"type": "image_url", "image_url": {"url": "data:audio/wav;base64,AAAA"}}]}]
    for call in (lambda: s.inference(msgs, 20), lambda: list(s.stream_inference(msgs, 20)), lambda: s.emote_inference(msgs, 20)):
        call()
    assert "[seen: A red circle.]" in brain.text() and "[heard: the secret word is banana]" in brain.text()
    assert "image_url" not in brain.text() and "data:" not in brain.text()
    assert len(senses.requests) == 3                                              # 2 descriptions + 1 transcript, cached


def test_video_payload_is_seen_alone_and_answered_by_the_brain(pair):
    s, brain, senses = pair
    r = s.video_inference_payload([{"role": "developer", "content": "PERSONA"}, {"role": "user", "content": "which way?"}], jpeg(1) + jpeg(2))
    assert r["choices"][0]["message"]["content"] == "brain says hi."
    assert "PERSONA" not in senses.text() and "which way?" in senses.text()
    assert "PERSONA" in brain.text() and "[camera: A red circle.]" in brain.text()


def test_telemetry_never_runs_a_model(pair):
    s, brain, senses = pair
    t = s.get_token_telemetry([{"role": "user", "content": [{"type": "text", "text": "x"}, img()]}])
    assert t["total_prompt_tokens"] > 1000 and brain.requests == senses.requests == []


def test_images_fit_half_the_media_context(pair):
    s, _, senses = pair
    s.inference([{"role": "user", "content": [{"type": "text", "text": "x"}] + [img(i) for i in range(40)]}], 20)
    assert sum(p["type"] == "image_url" for p in senses.requests[0]["messages"][-1]["content"]) == 16   # 32768 / 2 / 1024


def test_text_survives_a_dead_media_server_and_it_reconnects(mod):
    brain = FakeLlama({"vision": False, "audio": False}, 8192, lambda b, k: "brain says hi.")
    probe = FakeLlama({"vision": True, "audio": True}, 8192, senses_reply); port = probe.http.server_address[1]; probe.stop()
    s = mod.Gemma4DualServer(server_url=brain.url, media_url=f"http://127.0.0.1:{port}", media_startup_timeout=0.5)
    assert not s.supports_vision
    assert s.inference([{"role": "user", "content": [{"type": "text", "text": "q"}, img()]}], 20) == "brain says hi."
    assert "could not be viewed" in brain.text()
    with pytest.raises(RuntimeError, match="not reachable"):
        s.image_inference("x", jpeg())
    senses = FakeLlama({"vision": True, "audio": True}, 8192, senses_reply, port=port)
    s._senses_tried = 0
    assert s.image_inference("x", jpeg())["choices"][0]["message"]["content"] == "A red circle." and s.supports_vision
    brain.stop(); senses.stop()


def test_same_url_twice_is_refused_and_cli_url_names_the_brain_only(mod, monkeypatch):
    brain = FakeLlama({"vision": False, "audio": False}, 8192, lambda b, k: "b")
    senses = FakeLlama({"vision": True, "audio": True}, 8192, senses_reply)
    with pytest.raises(ValueError):
        mod.Gemma4DualServer(server_url=brain.url, media_url=brain.url + "/v1")
    monkeypatch.setattr(mod._base.args, "server_url", brain.url)
    s = mod.Gemma4DualServer(media_url=senses.url, media_startup_timeout=5)
    assert s.client.base_url == brain.url and s._senses.client.base_url == senses.url and mod._base.args.server_url == brain.url
    assert mod._base._ACTIVE_SERVER_INSTANCE is s
    brain.stop(); senses.stop()


def test_config(mod, pair, tmp_path):
    _, brain, senses = pair
    c = tmp_path / "c.json"
    c.write_text(json.dumps({"instruction_path": "/x", "llama_server_url": brain.url, "media_server_url": senses.url, "spoken_input": "direct"}))
    s = mod.DualInitConfig.build(str(c)).make_server()
    assert isinstance(s, mod.Gemma4DualServer) and s.spoken_input == "direct" and s.media_url == senses.url


def test_over_pyro_errors_and_streams(pair):
    s, *_ = pair
    d = Pyro5.api.Daemon(host="127.0.0.1", port=0)
    uri = d.register(s, objectId="void")
    threading.Thread(target=d.requestLoop, daemon=True).start()
    with Pyro5.api.Proxy(uri) as p:
        assert p.image_inference("What?", jpeg())["choices"][0]["message"]["content"] == "A red circle."
        assert list(p.stream_sentence_inference([{"role": "user", "content": "hi"}], 20)) == ["brain says hi."]
        assert p.audio_input_inference([], *A) == "brain says hi."
    d.shutdown()


def test_conversation_routes_media_and_keeps_words(mod, pair):
    from conversation.dual_gateway import DualGateway
    from conversation.model import SessionConfig, SessionRecord
    from conversation.session import ConversationSession
    from conversation.store import InMemoryConversationStore
    s, brain, senses = pair
    store = InMemoryConversationStore()
    rec = SessionRecord("s1", "default", "t", SessionConfig(instructions="PERSONA-X", user_name="Andy"))
    store.create_session(rec)
    c = ConversationSession(rec, store, DualGateway(s))
    list(c.submit_text("my name is Andy", "Andy"))
    out = c.submit_video(b"".join(jpeg(i) for i in range(30)), {"present": ["Andy"]}, {"max_frames": 30})
    assert out["entry"]["text"] == "A red circle." and out["entry"]["meta"]["frames"] == 16
    seen = json.dumps(senses.requests[-1]["messages"])
    assert "PERSONA-X" not in seen and "my name is Andy" not in seen and "eyes of an assistant" in seen and "[camera]" in seen
    assert "[scene] present: Andy" in seen                                        # face ID's names are part of the payload
    assert c.submit_image(jpeg(), "What is it?", "Andy")["entry"]["text"].endswith("A red circle.")
    n = len(senses.requests)
    ev = list(c.submit_audio(AUDIO.tobytes(), 16000, "float32", [1600], "Andy"))
    assert ev[-1]["status"] == "COMMITTED" and len(senses.requests) == n + 1
    assert [e for e in c.history() if e["modality"] == "AUDIO"][0]["text"] == "the secret word is banana"
    list(c.submit_text("what did I say?", "Andy"))
    last = json.dumps(brain.requests[-1]["messages"])
    assert "the secret word is banana" in last and "A red circle." in last and "image_url" not in brain.text()
