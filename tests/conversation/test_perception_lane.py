"""The perception lane: a document summary waits for a picture being described; camera frames still drop (2026-12-01)."""
import threading
import time

from conftest import FakeGateway

from conversation.model import EntryKind, SessionConfig
from conversation.registry import SessionRegistry
from conversation.store import InMemoryConversationStore

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


def make(vision_delay):
    gw = FakeGateway(vision_reply="A blue square.", vision_delay=vision_delay)
    config = SessionConfig(user_name="Andy", assistant_name="Void", turn_timeout_s=5, speech_wait_s=2)
    s, _ = SessionRegistry(InMemoryConversationStore(), gw, lambda p, c: config).open("default", "pc")
    return s, gw


def test_a_document_dropped_while_a_picture_is_described_still_gets_its_summary():
    s, gw = make(vision_delay=0.6)
    t = threading.Thread(target=s.submit_image, args=(JPEG,), kwargs={"prompt": "Describe it."})
    t.start()
    time.sleep(0.1)                                   # the picture is being described now
    out = s.submit_document("r.pdf", "The launch code is ZEBRA-7.", "Andy", {"summarize": True})
    t.join(5)
    assert out["summary_entry"] is not None and out["summary_entry"]["text"].startswith("Summary of r.pdf")
    kinds = [(e.kind, e.modality.value) for e in s._entries if e.kind is EntryKind.PERCEPTION]
    assert kinds == [(EntryKind.PERCEPTION, "IMAGE"), (EntryKind.PERCEPTION, "DOCUMENT")]   # the picture first


def test_camera_frames_are_still_dropped_while_busy():
    s, gw = make(vision_delay=0.6)
    t = threading.Thread(target=s.submit_image, args=(JPEG,))
    t.start()
    time.sleep(0.1)
    entry, ran = s._perceive(["[camera] a frame"], [], None, {}, lambda text: None)    # wait_s=0: the video path
    t.join(5)
    assert (entry, ran) == (None, False)
