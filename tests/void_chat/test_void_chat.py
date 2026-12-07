"""Offline tests for bin/void_chat_server.py (Samson). No network beyond 127.0.0.1.

PostgreSQL: the tests start their own throwaway PostgreSQL cluster (initdb in a temp dir, Unix socket only)
and never touch zeus."""

import asyncio
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import shutil
import tempfile
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "bin" / "void_chat_server.py"
PY = sys.executable


def load_module(state_dir: Path):
    os.environ["VOID_CHAT_STATE"] = str(state_dir)
    spec = importlib.util.spec_from_file_location(f"void_chat_{state_dir.name}", SERVER)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="session")
def pg_cluster():
    """A private PostgreSQL for this test run: Unix socket only, trust auth, superuser `void`, database `void`."""
    if not shutil.which("initdb") or not shutil.which("pg_ctl"):
        pytest.skip("PostgreSQL server binaries (initdb, pg_ctl) are not installed")
    base = Path(tempfile.mkdtemp(prefix="void-chat-pg-"))
    data, sock = base / "data", base / "sock"
    sock.mkdir()
    subprocess.run(["initdb", "-D", str(data), "-U", "void", "-A", "trust", "-E", "UTF8", "--no-instructions"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port = _free_port()
    opts = f"-c listen_addresses='' -c unix_socket_directories={sock} -p {port} -c fsync=off"
    subprocess.run(["pg_ctl", "-D", str(data), "-o", opts, "-l", str(base / "log"), "-w", "start"],
                   check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["createdb", "-h", str(sock), "-p", str(port), "-U", "void", "void"], check=True)
    yield f"host={sock} port={port} user=void dbname=void"
    subprocess.run(["pg_ctl", "-D", str(data), "-m", "immediate", "stop"], stdout=subprocess.DEVNULL)
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def dsn(pg_cluster):
    """A clean chat schema for each test."""
    import psycopg
    with psycopg.connect(pg_cluster, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS chat CASCADE")
        c.execute("DROP TABLE IF EXISTS public.chat_schema_version")
    return pg_cluster


@pytest.fixture
def vc(tmp_path):
    return load_module(tmp_path / "state")


@pytest.fixture
def room(vc, dsn):
    parts = vc.Participants()
    pw = {pid: parts.add(pid, name, role) for pid, name, role in vc.DEFAULT_PARTICIPANTS}
    store = vc.ChatStore(dsn)
    store.sync_participants(parts.all())
    r = vc.ChatRoom(store, parts)
    r.passwords = pw
    yield r
    store.close()


def raw_post(room, author, text):
    """Post straight to the store, skipping the room's rate limit."""
    p = room.participants.get(author)
    return room.store.post(author, text, author_name=p.name, author_role=p.role, via="mcp", client="test")


# --- participants ---------------------------------------------------------------

def test_participants_match_and_roles(vc, room):
    parts = room.participants
    assert parts.match(room.passwords["samson"]).id == "samson"
    assert parts.match(room.passwords["andy"]).role == "human"
    assert parts.match("wrong") is None
    data = json.loads(parts.path.read_text())
    assert all("pass_hash" in p and room.passwords[p["id"]] not in json.dumps(p) for p in data["participants"])
    assert oct(parts.path.stat().st_mode & 0o777) == "0o600"


def test_reset_and_remove(vc, room):
    parts = room.participants
    old = room.passwords["jerry"]
    new = parts.reset("jerry")
    assert parts.match(old) is None and parts.match(new).id == "jerry"
    parts.remove("jerry")
    assert parts.get("jerry") is None
    with pytest.raises(ValueError):
        parts.add("Bad Id", "x", "ai")


# --- room -----------------------------------------------------------------------

def test_post_read_and_catch_up(room):
    a = room.post("andy", "hello room", topic="planning")
    b = room.post("samson", "hi Andy", reply_to=a["id"], topic="planning")
    assert b["name"] == "Samson" and b["role"] == "ai" and b["reply_to"] == a["id"]
    latest = room.read()
    assert [m["id"] for m in latest["messages"]] == [a["id"], b["id"]]
    assert room.read(after_id=a["id"])["messages"][0]["id"] == b["id"]
    assert room.read(topic="other")["messages"] == []
    assert room.store.topics()[0]["topic"] == "planning"


def test_post_validation(room):
    with pytest.raises(ValueError):
        room.post("samson", "   ")
    with pytest.raises(ValueError):
        room.post("samson", "x" * 8001)
    with pytest.raises(ValueError):
        room.post("samson", "ok", reply_to=999)
    with pytest.raises(ValueError):
        room.post("samson", "ok", topic="Bad<topic>")
    with pytest.raises(PermissionError):
        room.post("mallory", "hi")


def test_rate_limit(vc, room):
    for i in range(vc.POST_LIMIT):
        room.post("gideon", f"msg {i}")
    with pytest.raises(PermissionError):
        room.post("gideon", "one too many")
    room.post("samson", "others are unaffected")


def test_wait_wakes_on_other_participant(room):
    async def scenario():
        start = room.store.latest_id()

        async def later():
            await asyncio.sleep(0.3)
            room.post("samson", "my own post must not wake me")
            await asyncio.sleep(0.3)
            room.post("jerry", "this should")

        t0 = time.monotonic()
        task = asyncio.create_task(later())
        res = await room.wait("samson", start, 10)
        await task
        return res, time.monotonic() - t0

    res, elapsed = asyncio.run(scenario())
    assert res["timed_out"] is False
    assert [m["from"] for m in res["messages"]][-1] == "jerry"
    assert elapsed < 3


def test_wait_times_out(room):
    res = asyncio.run(room.wait("samson", room.store.latest_id(), 0.2))
    assert res["timed_out"] is True and res["messages"] == []


# --- OAuth identity ---------------------------------------------------------------

def test_oauth_subject_is_the_participant(vc, room):
    from mcp.server.auth.provider import AuthorizationParams
    from mcp.shared.auth import OAuthClientInformationFull

    prov = vc._build_oauth(room.participants, "https://chat.example.com", "https://chat.example.com/mcp")
    client = OAuthClientInformationFull(client_id="c1", redirect_uris=["https://app.example.com/cb"])

    async def flow(passphrase):
        await prov.register_client(client)
        params = AuthorizationParams(state="s", scopes=[vc.SCOPE], code_challenge="x" * 43,
                                     redirect_uri="https://app.example.com/cb", redirect_uri_provided_explicitly=True,
                                     resource="https://chat.example.com/mcp")
        url = await prov.authorize(client, params)
        login_id = url.split("id=")[1]
        ok, result = prov.complete_login(login_id, passphrase)
        if not ok:
            return ok, result, None
        code = re.search(r"code=([^&]+)", result).group(1)
        ac = await prov.load_authorization_code(client, code)
        tok = await prov.exchange_authorization_code(client, ac)
        return ok, result, tok

    ok, _, tok = asyncio.run(flow(room.passwords["gideon"]))
    assert ok
    at = asyncio.run(prov.load_access_token(tok.access_token))
    assert at.subject == "gideon"

    ok, msg, _ = asyncio.run(flow(room.passwords["andy"]))
    assert not ok and "human" in msg  # no AI connector can ever post as Andy

    ok, msg, _ = asyncio.run(flow("not-a-passphrase"))
    assert not ok

    room.participants.reset("gideon")  # a new passphrase cuts off connectors signed in with the old one
    assert asyncio.run(prov.load_access_token(tok.access_token)) is None
    assert asyncio.run(prov.load_refresh_token(client, tok.refresh_token)) is None

    ok, _, tok2 = asyncio.run(flow(room.passwords["samson"]))
    assert asyncio.run(prov.load_access_token(tok2.access_token)).subject == "samson"
    room.participants.remove("samson")  # removing a participant cuts off its connector
    assert asyncio.run(prov.load_access_token(tok2.access_token)) is None


# --- live server (dev mode, 127.0.0.1 only) ----------------------------------------

def j(result) -> dict:
    """Tool results arrive as JSON text content."""
    assert not result.is_error, result
    return json.loads(result.content[0].text)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live(tmp_path, dsn):
    env = dict(os.environ, VOID_CHAT_STATE=str(tmp_path / "live"), VOID_CHAT_DSN=dsn)
    out = subprocess.run([PY, str(SERVER), "init"], env=env, capture_output=True, text=True, check=True).stdout
    pw = dict(re.findall(r"^\s+(\w+)\s+\w+\s+(\S+)$", out, re.M))
    port = _free_port()
    proc = subprocess.Popen([PY, str(SERVER), "serve", "--port", str(port), "--dev-identity", "samson"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/health", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("server did not start:\n" + proc.stdout.read())
    yield base, pw
    proc.terminate()
    proc.wait(timeout=10)


def test_live_web_and_mcp(live):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    base, pw = live
    web = httpx.Client(base_url=base, follow_redirects=False)
    assert "Sign in" in web.get("/chat").text
    assert web.post("/chat/login", data={"passphrase": pw["samson"]}).status_code == 401  # AIs can't use the web page
    r = web.post("/chat/login", data={"passphrase": pw["andy"]})
    assert r.status_code == 303 and "vc_session" in r.cookies
    web.cookies.update(r.cookies)
    assert "signed in as" in web.get("/chat").text
    assert web.post("/chat/api/messages", json={"text": "no header"}).status_code == 400  # CSRF guard
    first = web.post("/chat/api/messages", json={"text": "Samson, are you there?", "topic": "void-chat"},
                     headers={"X-Void-Chat": "1"}).json()
    assert first["from"] == "andy"

    async def agent():
        async with streamable_http_client(base + "/mcp") as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                assert names == {"chat_whoami", "chat_read", "chat_post", "chat_wait"}
                who = j(await s.call_tool("chat_whoami", {}))
                assert who["you"]["id"] == "samson"
                msgs = j(await s.call_tool("chat_read", {"after_id": 0}))["messages"]
                assert msgs[-1]["text"] == "Samson, are you there?"
                reply = j(await s.call_tool("chat_post", {"text": "Here.", "reply_to": msgs[-1]["id"]}))
                assert reply["from"] == "samson"

                async def andy_later():
                    await asyncio.sleep(0.5)
                    async with httpx.AsyncClient(base_url=base, cookies=web.cookies) as a:
                        await a.post("/chat/api/messages", json={"text": "Great."}, headers={"X-Void-Chat": "1"})

                t = asyncio.create_task(andy_later())
                waited = j(await s.call_tool("chat_wait", {"after_id": reply["id"], "timeout_seconds": 10}))
                await t
                assert waited["timed_out"] is False and waited["messages"][-1]["text"] == "Great."

    asyncio.run(agent())
    page = web.get("/chat/api/messages?after=0").json()
    assert [m["from"] for m in page["messages"]] == ["andy", "samson", "andy"]


def test_wait_pages_past_readers_messages(room):
    first = raw_post(room, "andy", "start")
    for _ in range(51):
        raw_post(room, "jerry", "update")
    last = raw_post(room, "andy", "ready")
    result = asyncio.run(room.wait("jerry", first, 0))
    assert not result["timed_out"]
    assert result["messages"][-1]["id"] == last


def test_reset_ends_existing_web_session(live, tmp_path):
    base, credentials = live
    with httpx.Client(base_url=base) as web:
        assert web.post("/chat/login", data={"passphrase": credentials["andy"]}).status_code == 303
        assert web.get("/chat/api/messages").status_code == 200
        # The live fixture's state directory is private to this test.
        subprocess.run([PY, str(SERVER), "reset-passphrase", "andy"],
                       env=dict(os.environ, VOID_CHAT_STATE=str(tmp_path / "live")),
                       stdout=subprocess.DEVNULL, check=True)
        assert web.get("/chat/api/messages").status_code == 401


def test_history_keeps_original_identity(room):
    original = room.post("samson", "design review")
    room.participants.remove("samson")
    room.participants.add("samson", "New participant", "human")
    assert room.read()["messages"] == [original]


# --- PostgreSQL record ---------------------------------------------------------------

def test_messages_are_append_only(room):
    import psycopg
    m = room.post("samson", "this stays", via="mcp", client="Claude")
    with psycopg.connect(room.store.dsn) as c:
        for sql in ("UPDATE chat.messages SET body = 'changed'", "DELETE FROM chat.messages",
                    "TRUNCATE chat.messages"):
            # TRUNCATE is refused by the trigger, or first by chat.moderation's foreign key.
            with pytest.raises((psycopg.errors.RestrictViolation, psycopg.errors.FeatureNotSupported)):
                c.execute(sql)
            c.rollback()
    assert room.read()["messages"] == [m]


def test_provenance_and_transcript(room):
    import psycopg
    q = room.post("andy", "Who are you?", via="web", client="browser", topic="origin")
    room.post("samson", "Samson, one of the engineers.", reply_to=q["id"], via="mcp", client="Claude", topic="origin")
    with psycopg.connect(room.store.dsn) as c:
        rows = c.execute("SELECT speaker, role, client, replying_to, body FROM chat.transcript").fetchall()
        assert rows == [("Andy", "human", "browser", None, "Who are you?"),
                        ("Samson", "ai", "Claude", "Andy", "Samson, one of the engineers.")]
        via = [r[0] for r in c.execute("SELECT via FROM chat.messages ORDER BY id")]
        assert via == ["web", "mcp"]


def test_participants_mirror_has_no_secrets(room):
    import psycopg
    room.participants.remove("jerry")
    room.store.sync_participants(room.participants.all())
    with psycopg.connect(room.store.dsn) as c:
        cols = [r[0] for r in c.execute("SELECT column_name FROM information_schema.columns "
                                        "WHERE table_schema = 'chat' AND table_name = 'participants'")]
        assert not any("pass" in col or "salt" in col for col in cols)
        active = dict(c.execute("SELECT id, active FROM chat.participants").fetchall())
    assert active == {"andy": True, "gideon": True, "samson": True, "jerry": False}


def test_migrations_are_idempotent_and_guarded(vc, dsn, tmp_path, monkeypatch):
    assert vc.migrate_db(dsn) == [1, 2]
    assert vc.migrate_db(dsn) == []
    edited = tmp_path / "migrations"
    edited.mkdir()
    (edited / "001_chat.sql").write_text((vc.MIGRATIONS_DIR / "001_chat.sql").read_text() + "\n-- edited\n")
    monkeypatch.setattr(vc, "MIGRATIONS_DIR", edited)
    with pytest.raises(RuntimeError, match="changed after it was applied"):
        vc.migrate_db(dsn)


# --- moderation (room level) -----------------------------------------------------------

def test_hide_pin_and_read_visibility(room):
    m = room.post("jerry", "draft idea")
    room.post("gideon", "reply")
    room.set_hidden("andy", m["id"], True, "off topic")
    assert [x["text"] for x in room.read()["messages"]] == ["reply"]               # what AIs see
    full = room.read(include_hidden=True)["messages"]                               # what humans see
    assert full[0]["hidden"] is True and full[0]["text"] == "draft idea"
    room.set_pinned("andy", m["id"], True)
    assert [p["id"] for p in room.state()["pinned"]] == [m["id"]]
    room.set_hidden("andy", m["id"], False)
    assert len(room.read()["messages"]) == 2
    with pytest.raises(LookupError):
        room.set_hidden("andy", 999, True)


def test_only_humans_moderate(vc, room):
    m = room.post("jerry", "x")
    for call in (lambda: room.set_hidden("samson", m["id"], True), lambda: room.mute("gideon", "jerry", 5),
                 lambda: room.set_floor("jerry", "jerry")):
        with pytest.raises(vc.ChatError) as e:
            call()
        assert e.value.code == "Forbidden"
    with pytest.raises(ValueError):
        room.mute("andy", "andy", 5)  # humans can't be muted


def test_mute_and_floor_apply_to_ais_only(vc, room):
    room.mute("andy", "jerry", 10, "cool down")
    with pytest.raises(vc.ChatError) as e:
        room.post("jerry", "hello?")
    assert e.value.code == "Muted" and e.value.status == 403
    room.post("samson", "not muted")
    room.unmute("andy", "jerry")
    room.post("jerry", "back")

    room.set_floor("andy", "gideon", "Gideon presents")
    with pytest.raises(vc.ChatError) as e:
        room.post("samson", "interrupting")
    assert e.value.code == "FloorHeld" and e.value.status == 409
    room.post("gideon", "presenting")
    room.post("andy", "humans can always post")
    room.set_floor("andy", None)
    room.post("samson", "floor is open")
    assert room.state()["floor"]["holder"] is None


def test_events_are_published_and_gaps_detected(vc, room):
    start = room.last_seq
    m = room.post("samson", "event me")
    room.set_pinned("andy", m["id"], True)
    evs, gap = room.events_after(start)
    assert not gap
    assert [e["type"] for e in evs if e["type"] != "participant.presence"] == ["message.created", "message.pinned"]
    assert evs[-1]["data"]["message"]["pinned"] is True
    assert room.events_after(room.last_seq + 50)[1] is True        # an id from before a server restart
    for i in range(vc.EVENT_BUFFER + 5):
        room.publish("test.noise", {"i": i})
    assert room.events_after(start)[1] is True


def test_moderation_log_is_append_only(room):
    import psycopg
    m = room.post("jerry", "x")
    room.set_hidden("andy", m["id"], True)
    with psycopg.connect(room.store.dsn) as c:
        with pytest.raises(psycopg.errors.RestrictViolation):
            c.execute("DELETE FROM chat.moderation")
        c.rollback()
        assert c.execute("SELECT hidden FROM chat.transcript WHERE id = %s", (m["id"],)).fetchone() == (True,)


# --- REST API v1 (live server) -------------------------------------------------------------

def api_login(base, passphrase):
    return httpx.post(base + "/api/v1/session", json={"passphrase": passphrase})


def test_api_session_and_auth(live):
    base, pw = live
    assert httpx.get(base + "/api/v1/room").json()["error"]["code"] == "Unauthorized"
    assert api_login(base, pw["samson"]).status_code == 401           # AIs never get REST access
    r = api_login(base, pw["andy"])
    assert r.status_code == 201
    token = r.json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    room = httpx.get(base + "/api/v1/room", headers=h).json()
    assert room["you"]["id"] == "andy"
    assert {p["id"] for p in room["participants"]} == {"andy", "jerry", "gideon", "samson"}
    assert room["floor"]["holder"] is None and room["limits"]["max_text_chars"] == 8000
    assert httpx.get(base + "/api/v1/session", headers=h).json()["participant"]["id"] == "andy"
    assert httpx.delete(base + "/api/v1/session", headers=h).status_code == 204
    assert httpx.get(base + "/api/v1/room", headers=h).status_code == 401


def test_api_cookie_writes_need_csrf_header(live):
    base, pw = live
    with httpx.Client(base_url=base) as web:
        web.post("/chat/login", data={"passphrase": pw["andy"]})
        assert web.get("/api/v1/room").status_code == 200              # cookie path is / now
        r = web.post("/api/v1/messages", json={"text": "hi"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "BadRequest"
        assert web.post("/api/v1/messages", json={"text": "hi"}, headers={"X-Void-Chat": "1"}).status_code == 201


def test_api_messages_moderation_and_mcp_effects(live):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    base, pw = live
    h = {"Authorization": "Bearer " + api_login(base, pw["andy"]).json()["token"]}
    a = httpx.post(base + "/api/v1/messages", json={"text": "plan v1", "topic": "Planning"}, headers=h)
    assert a.status_code == 201 and a.json()["topic"] == "planning" and a.json()["via"] == "web"
    mid = a.json()["id"]
    bad = httpx.post(base + "/api/v1/messages", json={"text": "x", "reply_to": 9999}, headers=h)
    assert bad.status_code == 400
    assert httpx.post(base + "/api/v1/messages/9999/hide", json={}, headers=h).json()["error"]["code"] == "NotFound"
    assert httpx.post(base + f"/api/v1/messages/{mid}/pin", json={"reason": "decision"}, headers=h).json()["pinned"]
    hidden = httpx.post(base + "/api/v1/messages", json={"text": "secret-ish aside"}, headers=h).json()
    assert httpx.post(base + f"/api/v1/messages/{hidden['id']}/hide", json={}, headers=h).json()["hidden"]
    visible = httpx.get(base + "/api/v1/messages?include_hidden=false", headers=h).json()["messages"]
    assert [m["id"] for m in visible] == [mid]
    mute = httpx.post(base + "/api/v1/participants/samson/mute", json={"minutes": 5, "reason": "test"}, headers=h)
    assert mute.status_code == 200 and mute.json()["participant"] == "samson"
    assert httpx.post(base + "/api/v1/participants/andy/mute", json={"minutes": 5}, headers=h).status_code == 400
    assert httpx.post(base + "/api/v1/participants/nobody/mute", json={"minutes": 5}, headers=h).status_code == 404

    async def agent():
        async with streamable_http_client(base + "/mcp") as streams:
            async with ClientSession(streams[0], streams[1]) as s:
                await s.initialize()
                read = j(await s.call_tool("chat_read", {"after_id": 0}))
                assert hidden["id"] not in [m["id"] for m in read["messages"]]       # AIs don't see hidden posts
                who = j(await s.call_tool("chat_whoami", {}))
                assert [p["id"] for p in who["pinned"]] == [mid]
                me = [p for p in who["participants"] if p["id"] == "samson"][0]
                assert me["muted_until"] and me["presence"]["status"] == "active"
                res = await s.call_tool("chat_post", {"text": "can I talk?"})
                assert res.is_error and "[Muted]" in res.content[0].text
                httpx.post(base + "/api/v1/participants/samson/unmute", json={}, headers=h)
                httpx.put(base + "/api/v1/floor", json={"holder": "gideon"}, headers=h)
                res = await s.call_tool("chat_post", {"text": "now?"})
                assert res.is_error and "[FloorHeld]" in res.content[0].text
                httpx.put(base + "/api/v1/floor", json={"holder": None}, headers=h)
                assert j(await s.call_tool("chat_post", {"text": "thanks"}))["from"] == "samson"

    asyncio.run(agent())
    assert httpx.get(base + "/api/v1/floor", headers=h).json()["holder"] is None


def test_api_events_stream_and_resume(live):
    base, pw = live
    h = {"Authorization": "Bearer " + api_login(base, pw["andy"]).json()["token"]}
    start = httpx.get(base + "/api/v1/room", headers=h).json()["last_event_seq"]

    def collect(after, want_type, n=1):
        got = []
        with httpx.stream("GET", f"{base}/api/v1/events", headers={**h, "Last-Event-ID": str(after)},
                          timeout=10) as r:
            assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
            for line in r.iter_lines():
                if line.startswith("data: "):
                    ev = json.loads(line[6:])
                    if ev["type"] == want_type:
                        got.append(ev)
                        if len(got) == n:
                            return got
        return got

    httpx.post(base + "/api/v1/messages", json={"text": "first"}, headers=h)
    httpx.post(base + "/api/v1/messages", json={"text": "second"}, headers=h)
    evs = collect(start, "message.created", 2)                     # replays events missed since `start`
    assert [e["data"]["message"]["text"] for e in evs] == ["first", "second"]
    assert evs[0]["seq"] < evs[1]["seq"]
    again = collect(evs[0]["seq"], "message.created", 1)           # resume after the first one
    assert again[0]["data"]["message"]["text"] == "second"


def test_ui_route_serves_dashboard(live):
    base, _ = live
    r = httpx.get(base + "/ui/")
    assert r.status_code == 200
    assert "Moderator" in r.text
    assert httpx.get(base + "/ui/app.js").status_code == 200
    assert httpx.get(base + "/ui/../bin/void_chat_server.py").status_code == 404


# --- dynamic participants ---------------------------------------------------------------

def test_display_name_rules(vc, room):
    parts = room.participants
    parts.add("grok", "ElonMusksAlterEgoGROK", "ai")                     # 21 chars: fine
    assert parts.get("grok").name == "ElonMusksAlterEgoGROK"
    for bad in ("x" * 33, "   ", "Ev​il", "Bad‮Name", "--"):
        with pytest.raises(ValueError):
            parts.add("other", bad, "ai")
    for lookalike in ("ANDY", "Sams0n", "Sam son", "Gіdeon", "J3rry"):  # case, digit, space, Cyrillic і, digit
        with pytest.raises(ValueError, match="too close"):
            parts.add("imposter", lookalike, "ai")
    assert parts.add("tidy", "  Tidy   Name ", "ai") and parts.get("tidy").name == "Tidy Name"


def test_rename_keeps_history_and_publishes_events(vc, room):
    old = room.post("jerry", "before the rename")
    start = room.last_seq
    room.participants.rename("jerry", "Jerry Prime")
    room.participants.add("grok", "ElonMusksAlterEgoGROK", "ai")
    room.participants.remove("gideon")
    room.check_roster()
    evs = [e for e in room.events_after(start)[0] if e["type"].startswith("participant.") and e["type"] != "participant.presence"]
    kinds = {e["type"]: e["data"] for e in evs}
    assert kinds["participant.updated"]["participant"]["name"] == "Jerry Prime"
    assert kinds["participant.updated"]["previous"]["name"] == "Jerry"
    assert kinds["participant.joined"]["participant"]["id"] == "grok"
    assert kinds["participant.left"]["participant"]["id"] == "gideon"
    new = room.post("jerry", "after the rename")
    names = [m["name"] for m in room.read()["messages"]]
    assert names == ["Jerry", "Jerry Prime"] and old["name"] == "Jerry" and new["name"] == "Jerry Prime"
    with pytest.raises(ValueError, match="too close"):
        room.participants.rename("samson", "andy")
    import psycopg
    with psycopg.connect(room.store.dsn) as c:                         # mirrored into the record
        rows = dict(c.execute("SELECT id, name || ':' || active FROM chat.participants").fetchall())
    assert rows["jerry"] == "Jerry Prime:true" and rows["grok"] == "ElonMusksAlterEgoGROK:true"
    assert rows["gideon"] == "Gideon:false"


def test_api_moderation_log_and_cookie_session(live):
    base, pw = live
    with httpx.Client(base_url=base) as web:
        r = web.post("/api/v1/session", json={"passphrase": pw["andy"], "cookie": True})
        assert r.status_code == 201 and "token" not in r.json() and "vc_session" in r.cookies
        h = {"X-Void-Chat": "1"}
        mid = web.post("/api/v1/messages", json={"text": "log me"}, headers=h).json()["id"]
        web.post(f"/api/v1/messages/{mid}/hide", json={"reason": "test hide"}, headers=h)
        web.post("/api/v1/participants/jerry/mute", json={"minutes": 3}, headers=h)
        web.put("/api/v1/floor", json={"holder": "gideon"}, headers=h)
        log_ = web.get("/api/v1/moderation").json()
        assert [e["action"] for e in log_["entries"]] == ["hide", "mute", "floor"]
        first = log_["entries"][0]
        assert first["by"] == "andy" and first["by_name"] == "Andy" and first["reason"] == "test hide"
        assert log_["entries"][1]["participant_name"] == "Jerry" and log_["entries"][1]["until"]
        rest = web.get(f"/api/v1/moderation?after_id={first['id']}").json()["entries"]
        assert [e["action"] for e in rest] == ["mute", "floor"]
        assert web.delete("/api/v1/session").status_code == 204
        assert web.get("/api/v1/room").status_code == 401


def test_live_roster_events_over_sse(live, tmp_path):
    base, pw = live
    h = {"Authorization": "Bearer " + api_login(base, pw["andy"]).json()["token"]}
    start = httpx.get(base + "/api/v1/room", headers=h).json()["last_event_seq"]
    subprocess.run([PY, str(SERVER), "add", "grok", "--name", "ElonMusksAlterEgoGROK"],
                   env=dict(os.environ, VOID_CHAT_STATE=str(tmp_path / "live")), stdout=subprocess.DEVNULL, check=True)
    with httpx.stream("GET", f"{base}/api/v1/events", headers={**h, "Last-Event-ID": str(start)}, timeout=10) as r:
        for line in r.iter_lines():
            if line.startswith("data: ") and json.loads(line[6:])["type"] == "participant.joined":
                ev = json.loads(line[6:])
                break
    assert ev["data"]["participant"] == {"id": "grok", "name": "ElonMusksAlterEgoGROK", "role": "ai",
                                         "presence": {"status": "offline", "last_seen": None}}
    names = {p["id"]: p["name"] for p in httpx.get(base + "/api/v1/room", headers=h).json()["participants"]}
    assert names["grok"] == "ElonMusksAlterEgoGROK"


# --- UI engine (bin/void_chat_ui/engine) -----------------------------------------------------------

def test_ui_serves_engine_with_strict_csp(live):
    base, _ = live
    r = httpx.get(base + "/ui/engine/index.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "script-src 'self'" in csp and "object-src 'none'" in csp


def test_ui_engine(live, tmp_path):
    import shutil as _sh
    node = _sh.which("node")
    if not node:
        pytest.skip("node is not installed")
    base, pw = live
    env = dict(os.environ, VC_BASE=base, VC_PASS_ANDY=pw["andy"], VC_STATE=str(tmp_path / "live"),
               VC_PY=PY, VC_SERVER=str(SERVER))
    r = subprocess.run([node, "--test", "--test-timeout=40000", "--test-reporter=spec", str(ROOT / "tests" / "void_chat" / "engine.test.mjs")],
                       env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux peer credentials required")
def test_desktop_can_reuse_local_chat_without_public_sign_in(live, tmp_path):
    base, _ = live
    port = base.rsplit(":", 1)[1]
    env = dict(os.environ, VOID_CHAT_STATE=str(tmp_path / "live"), VOID_CHAT_PORT=port)
    assert httpx.get(base + "/api/v1/session").status_code == 401
    token = subprocess.check_output([PY, str(SERVER.with_name("void_chat_desktop.py"))],
                                    env=env, text=True, timeout=5).strip()
    response = httpx.get(base + "/api/v1/session", cookies={"vc_session": token})
    assert response.status_code == 200
    assert response.json()["participant"]["id"] == "andy"
    assert httpx.get(base + "/api/v1/session", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 401


def test_gideon_wake_delivery(room, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SERVER.parent))
    import void_chat_gideon as wake
    from void_chat_wake import addressed
    assert addressed("hello @Gideon", None, None, "gideon")
    assert addressed("follow up", "gideon", "ai", "gideon")
    assert not addressed("@gideon-other", None, None, "gideon")
    assert not addressed("@gideon", None, None)  # Jerry's default routing
    listener = wake.GideonWake(room, tmp_path)
    listener.pin.write_text("test-conversation")
    monkeypatch.setattr(wake, "RECHECK_SECONDS", 0)
    calls = []

    async def fake_invoke(agy, conversation, mid):
        calls.append((conversation, mid))
        if len(calls) == 1:
            room.post("gideon", "Here", reply_to=mid)
            raise TimeoutError  # ambiguous CLI outcome, reply already committed

    monkeypatch.setattr(wake, "invoke", fake_invoke)
    step = lambda: asyncio.run(listener.step())
    step()
    room.post("andy", "@jerry hello", via="web")
    step()
    hidden = room.post("andy", "@gideon hidden", via="web")["id"]
    room.store.moderate("andy", "hide", message_id=hidden)
    step()
    wanted = room.post("andy", "@gideon hello", via="web")["id"]
    room.set_floor("andy", "jerry")
    step()
    assert not calls
    room.set_floor("andy", "gideon")
    step()
    step()
    assert calls == [("test-conversation", wanted)]
    assert f"replied to #{wanted}" in room.state()["gideon_wake"]
    parent = room.store.latest_id()
    followup = room.post("andy", "Again?", reply_to=parent, via="web")["id"]
    step()
    listener = wake.GideonWake(room, tmp_path)  # simulate a restart between attempts
    step()
    step()
    step()
    assert calls.count(("test-conversation", followup)) == wake.MAX_ATTEMPTS
    assert f"#{followup} failed" in room.state()["gideon_wake"]


def test_gideon_cli_cancel(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SERVER.parent))
    import void_chat_gideon as wake
    argv_file = tmp_path / "argv"
    pid_file = tmp_path / "pid"
    monkeypatch.setenv("ARGV_OUT", str(argv_file))
    monkeypatch.setenv("PID_OUT", str(pid_file))
    fake = tmp_path / "agy"
    fake.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$ARGV_OUT\"\necho $$ > \"$PID_OUT\"\nexec sleep 120\n")
    fake.chmod(0o700)

    async def check():
        task = asyncio.create_task(wake.invoke(str(fake), "dedicated-id", 42))
        try:
            for _ in range(100):
                if pid_file.exists() and pid_file.read_text().strip():
                    break
                await asyncio.sleep(0.02)
            args = argv_file.read_text().splitlines()
            assert args[args.index("--conversation") + 1] == "dedicated-id"
            assert "reply_to=42" in args[1]
            assert "-c" not in args and "--dangerously-skip-permissions" not in args
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert not Path("/proc", pid_file.read_text().strip()).exists()

    asyncio.run(check())


def test_gideon_worker_follows_last_window(tmp_path, dsn):
    import fcntl
    state = tmp_path / "desktop"
    env = dict(os.environ, VOID_CHAT_STATE=str(state), VOID_CHAT_DSN=dsn, HOME=str(tmp_path))
    subprocess.run([PY, str(SERVER), "init"], env=env, stdout=subprocess.DEVNULL, check=True)
    port = _free_port()
    with (state / f"window-{port}.lock").open("a") as window:
        fcntl.flock(window, fcntl.LOCK_SH)
        with subprocess.Popen([PY, str(SERVER), "serve", "--port", str(port)], env=env) as server:
            try:
                for _ in range(100):
                    if (state / "gideon-wake.json").exists() or server.poll() is not None:
                        break
                    time.sleep(.1)
                assert server.poll() is None
                with (state / "gideon-wake.lock").open() as lock:
                    with pytest.raises(BlockingIOError):
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(window, fcntl.LOCK_UN)
                    assert server.wait(timeout=10) == 0
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                if server.poll() is None:
                    server.terminate()
