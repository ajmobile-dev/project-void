"""Offline tests for the Pegasus services added in ai-development version-2 (Beck, 2026-11-27)."""

import datetime as dt
import json
import socket
import sys
import threading

import pytest

from pegasus.llm_database_stuff.documents import extract_text
from pegasus.llm_database_stuff.postgres import PostgresService, check_ident, single_statement
from pegasus.utilities import aws_ops, cameras, media, network, news, routes, shell, speech_in, speech_out, weather
from pegasus.utilities.time_calendar import TimeService, now_info


# ---- time / weather / news / routes ------------------------------------------------------------
def test_now_info_formats_and_converts():
    fixed = dt.datetime(2026, 11, 27, 18, 5, 9, tzinfo=dt.timezone.utc)
    info = now_info("America/New_York", fixed)
    assert info["time"] == "1:05 PM" and info["weekday"] == "Friday"
    assert info["utc"] == "2026-11-27 18:05:09 UTC" and info["utc_offset"] == "-0500"
    assert TimeService().convert("2026-11-27T18:05:09+00:00", "Europe/Madrid")["time"] == "7:05 PM"
    with pytest.raises(ValueError):
        now_info("Mars/Olympus")


def test_weather_parsers():
    g = weather.parse_google_current({"weatherCondition": {"description": {"text": "Sunny"}},
                                      "temperature": {"degrees": 51.2, "unit": "FAHRENHEIT"},
                                      "wind": {"speed": {"value": 7, "unit": "MILES_PER_HOUR"},
                                               "direction": {"cardinal": "NW"}},
                                      "relativeHumidity": 40}, "Queens, NY", 40.7, -73.8)
    assert g["condition"] == "Sunny" and g["temp_unit"] == "F" and g["wind_unit"] == "mph"
    w = weather.parse_wttr({"nearest_area": [{"areaName": [{"value": "Queens"}], "region": [{"value": "NY"}]}],
                            "current_condition": [{"weatherDesc": [{"value": "Clear"}], "temp_F": "50"}],
                            "weather": [{"date": "2026-11-27", "hourly": [{}] * 5}]})
    assert w["location"] == "Queens, NY" and w["condition"] == "Clear" and len(w["forecast"]) == 1


def test_news_urls_and_filters():
    assert news.topic_url("science").endswith("/topic/SCIENCE?hl=en-US&gl=US&ceid=US:en")
    assert "q=artificial+intelligence" in news.search_url("artificial intelligence")
    with pytest.raises(ValueError):
        news.topic_url("gossip")
    assert news.is_wins_article("https://www.audacy.com/1010wins/news/local/queens-fire")
    assert not news.is_wins_article("https://www.audacy.com/1010wins/news/local")
    items = news.entries_to_items([{"title": "A", "link": "l", "published": "p"}] * 3, 2)
    assert items == [{"title": "A", "link": "l", "published": "p", "source": None}] * 2


def test_route_summary():
    r = routes.summarize_route("A", "B", {"distanceMeters": 16093, "duration": "1500s", "staticDuration": "1200s",
                                          "travelAdvisory": {"speedReadingIntervals": [{"speed": "SLOW"}, {}]}})
    assert r["distance_miles"] == 10.0 and r["traffic_delay_min"] == 5.0
    assert r["segments_by_speed"] == {"SLOW": 1, "UNKNOWN": 1}


# ---- network / shell ---------------------------------------------------------------------------
def test_network_refuses_public_targets_and_finds_open_ports(monkeypatch):
    monkeypatch.delenv("PEGASUS_SCAN_ALLOW_PUBLIC", raising=False)
    with pytest.raises(PermissionError):
        network.check_scan_target("8.8.8.8")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    port = srv.getsockname()[1]
    threading.Thread(target=lambda: srv.accept(), daemon=True).start()
    out = network.NetworkService().check_ports("127.0.0.1", [port, 1], timeout=0.5)
    srv.close()
    assert out["open"] == [port] and out["checked"] == 2


def test_shell_allowlist_and_action_phrases(monkeypatch, tmp_path):
    svc = shell.ShellService()
    with pytest.raises(PermissionError):
        svc.run("rm_everything")
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps({"py_version": [sys.executable, "--version"]}))
    monkeypatch.setenv("PEGASUS_SHELL_ALLOWLIST", str(allow))
    res = svc.run("py_version")
    assert res["exit_code"] == 0 and "Python" in (res["stdout"] + res["stderr"])
    docs = tmp_path / "documents"
    docs.mkdir()
    (docs / "action-commands.list").write_text("turn on the\ndim the\nturn off\n")
    monkeypatch.setenv("DELORES_DOCUMENTS_DIR", str(docs))  # the documents directory lives outside git
    hit = svc.is_action_command("Dim the living room lights")
    assert hit["action"] and hit["phrase"] == "dim the" and hit["target"] == "living room lights"
    assert not svc.is_action_command("what is the capital of France")["action"]


# ---- AWS (fake EC2 client) -----------------------------------------------------------------------
class FakeEC2:
    def __init__(self):
        self.calls = []

    def describe_instances(self, **kw):
        self.calls.append(("describe", kw))
        inst = {"InstanceId": "i-123", "InstanceType": "g7e.2xlarge", "State": {"Name": "stopped"},
                "Tags": [{"Key": "Name", "Value": "node-1"}], "Placement": {"AvailabilityZone": "us-east-2a"}}
        return {"Reservations": [{"Instances": [inst]}]}

    def stop_instances(self, **kw):  # must never be called without confirm
        raise AssertionError("stop called")


def test_aws_changes_need_confirm(monkeypatch):
    fake = FakeEC2()
    monkeypatch.setattr(aws_ops.AwsService, "_ec2", staticmethod(lambda region=None: fake))
    svc = aws_ops.AwsService()
    plan = svc.change_type("node-1", "g7e.4xlarge")
    assert plan["done"] is False and plan["from_type"] == "g7e.2xlarge" and plan["needs"] == "confirm=True"
    assert svc.stop("node-1")["done"] is False
    assert svc.status("node-1")["name"] == "node-1"


def test_aws_launch_requires_a_key_pair_name_not_a_secret(monkeypatch):
    monkeypatch.delenv("PEGASUS_EC2_KEY_NAME", raising=False)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "do-not-use")
    with pytest.raises(ValueError, match="missing_key_pair"):
        aws_ops.AwsService().launch_spot("ami-1", "g7e.2xlarge", "test")
    assert aws_ops.sg_allows_ssh({"IpPermissions": [{"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
                                                      "IpRanges": [{"CidrIp": "1.2.3.4/32"}]}]})


# ---- cameras / media / speech ----------------------------------------------------------------------
def test_camera_urls_are_redacted_and_devices_listed(monkeypatch, tmp_path):
    monkeypatch.setenv("PEGASUS_CAMERA_NVR_URL", "rtsp://admin:secret@nvr:554/cam/realmonitor?channel=1")
    assert cameras.redact(cameras.configured_cameras()["nvr"]) == "rtsp://***@nvr:554/cam/realmonitor?channel=1"
    for i, name in ((0, "C922 Pro"), (1, "C922 Pro"), (2, "Brio")):
        (tmp_path / f"video{i}").mkdir()
        (tmp_path / f"video{i}" / "name").write_text(name)
    assert [d["index"] for d in cameras.list_v4l_devices(str(tmp_path))] == [0, 2]
    assert "secret" not in json.dumps(cameras.CameraService().list_cameras())


def test_media_helpers():
    assert media.safe_name("a/b: c?") == "a_b_ c"
    segs = media.speech_segments([(2.0, 5.0), (8.0, 9.0)], 12.0, 0.25)
    assert segs == [(0.0, 2.25), (4.75, 8.25), (8.75, 12.0)]
    assert media.speech_segments([], 3.0, 0.25) == [(0.0, 3.0)]


def test_speech_text_helpers():
    chunks = speech_out.chunk_text("First sentence. " + "word " * 60, max_chars=100)
    assert chunks[0] == "First sentence." and all(len(c) <= 100 for c in chunks)
    assert speech_in.route_utterance("Friday, turn on the lights", "friday") == \
        {"action": "acknowledge", "text": "turn on the lights"}
    assert speech_in.route_utterance("I told friday already", "friday")["action"] == "observe"
    assert speech_in.route_utterance("hello there", "friday")["action"] == "ignore"
    assert speech_in.closest_name("andie", ["Andy", "Eve", "George"])["match"] == "Andy"


def test_speech_effects_and_ranking():
    np = pytest.importorskip("numpy")
    from pegasus.utilities.faces import best_match
    from pegasus.utilities.speaker_id import rank

    out = speech_out.robotic(np.ones(100, dtype="float32") * 0.5, 16000)
    assert out.shape == (100,) and float(abs(out).max()) <= 1.0
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    assert rank(a, {"andy": a, "eve": b}, 0.5)["speaker"] == "andy"
    assert rank(np.array([0.6, 0.8]) * 0.1, {"andy": a}, 0.5)["speaker"] == "unknown"
    assert best_match(np.array([2.0, 0.0]), {"andy": a, "eve": b}, 0.45) == ("andy", 1.0)


# ---- database / documents / model setup ----------------------------------------------------------
def test_postgres_guards(monkeypatch):
    assert check_ident("public.docs") == "public.docs"
    with pytest.raises(ValueError):
        check_ident("docs; drop table x")
    with pytest.raises(ValueError):
        single_statement("select 1; delete from t")
    with pytest.raises(PermissionError):
        PostgresService(dsn="").query("delete from t")
    monkeypatch.delenv("PEGASUS_PG_ALLOW_WRITES", raising=False)
    with pytest.raises(PermissionError):
        PostgresService(dsn="").execute("update t set x = 1")


def test_document_text_and_vocab_guide():
    assert extract_text(b"hello", "txt")["text"] == "hello"
    with pytest.raises(ValueError):
        extract_text(b"x", "exe")
    from pegasus.model_setup_and_init.model_factory import ModelFactory

    rec = ModelFactory().recommend_vocab(54_000_000)
    assert rec["nearest_model_size"] == "50M" and rec["vocab_min"] == 4000 and rec["vocab_max"] == 16000


def test_wordpiece_tokenizer(data_root):
    pytest.importorskip("tokenizers")
    pytest.importorskip("transformers")
    from pegasus.model_setup_and_init.tokenizer_service import TokenizerService

    (data_root / "c.txt").write_text("the quick brown fox jumps over the lazy dog\n" * 50)
    out = TokenizerService().train_wordpiece("c.txt", "tok/wp", vocab_size=60, min_frequency=1)
    from transformers import AutoTokenizer

    ids = AutoTokenizer.from_pretrained(out["output_dir"])("the fox")["input_ids"]
    tok = AutoTokenizer.from_pretrained(out["output_dir"])
    assert tok.convert_ids_to_tokens(ids)[0] == "[CLS]" and tok.convert_ids_to_tokens(ids)[-1] == "[SEP]"


# ---- the model's tool library keeps its tool names ----------------------------------------------
def test_ajmobile_tools_keep_their_names():
    import importlib.util
    import inspect
    import pathlib

    path = pathlib.Path(__file__).resolve().parents[2] / "ai_function_lib" / "ajmobile_utils.py"
    if "pegasus" not in path.read_text(encoding="utf-8"):
        pytest.skip("ai_function_lib/ajmobile_utils.py is ai-python's frozen version (tool calling is frozen for "
                    "Andy's rework); this test covers the pegasus-backed one from ai-development")
    spec = importlib.util.spec_from_file_location("ajmobile_utils", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tools = {n for n, f in inspect.getmembers(mod, inspect.isfunction) if f.__module__ == "ajmobile_utils"
             and not n.startswith("_")}
    assert tools == {"get_the_time", "get_weather", "local_news", "top_stories"}
    assert all(inspect.getdoc(getattr(mod, n)) for n in tools)
    assert "current_time" in mod.get_the_time()


def test_web_allowlist_variables(monkeypatch):
    from pegasus.utilities.web_utils import allowed_hosts

    monkeypatch.setenv("PEGASUS_WEB_ALLOWLIST", "example.org, News.Example.com")
    assert allowed_hosts() == {"example.org", "news.example.com"}
    monkeypatch.delenv("PEGASUS_WEB_ALLOWLIST")
    monkeypatch.setenv("BECK_WEB_ALLOWLIST", "a.com")
    assert allowed_hosts() == {"a.com"}
