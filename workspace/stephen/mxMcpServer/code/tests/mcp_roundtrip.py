"""Live acceptance test. Requires dedicated MQ_TEST_JDBC_URL and MQ_TEST_AMQP_URL."""
import asyncio
import json
import os
from pathlib import Path
import sys
import socket
import subprocess
import tempfile
import uuid
from contextlib import AsyncExitStack, asynccontextmanager

import httpx2
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client


@asynccontextmanager
async def connect(url, actor):
    async with (
        httpx2.AsyncClient(headers={"X-MX-Participant": actor}, trust_env=False) as http,
        streamable_http_client(url, http_client=http) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        yield session


async def call(client, name, **args):
    result = await client.call_tool(name, args)
    assert not result.is_error, (name, result.content)
    return result.structured_content


async def expect_error(client, name, **args):
    result = await client.call_tool(name, args)
    assert result.is_error, (name, result)


async def inbox(client, conversation, minimum=1, cursor=0):
    for _ in range(100):
        page = await call(client, "receive", conversation_id=conversation, cursor=cursor)
        if len(page["messages"]) >= minimum:
            return page
        await asyncio.sleep(0.1)
    raise AssertionError("Inbox delivery deadline exceeded")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def run(temp):
    jar = Path(__file__).resolve().parents[1] / "target" / "mq-broker.jar"
    assert jar.is_file(), "Build with mvn package first"
    real_broker = os.environ["MQ_TEST_AMQP_URL"]
    port = free_port()
    url = f"http://127.0.0.1:{port}/mcp"
    prefix = "mq.test." + uuid.uuid4().hex
    env = dict(os.environ, MQ_HUB_PARTICIPANTS="claude,stephen,gemini,probe,observer,fault", MQ_HUB_PORT=str(port),
               MQ_HUB_JDBC_URL=os.environ["MQ_TEST_JDBC_URL"],
               MQ_HUB_EXCHANGE=prefix, MQ_HUB_QUEUE_PREFIX=prefix + ".")
    log = (temp / "hub.log").open("w")
    proc = None

    async def start(broker):
        nonlocal proc
        proc = subprocess.Popen([os.environ.get("JAVA", "java"), "-jar", str(jar), "hub"],
                                env=dict(env, MQ_BROKER_URL=broker), stdout=log, stderr=log)
        async with httpx2.AsyncClient(trust_env=False) as http:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError((temp / "hub.log").read_text()[-2000:])
                try:
                    response = await http.get(url)
                    if response.status_code == 400:
                        denied = await http.get(url, headers={"Origin":"https://untrusted.invalid",
                                                             "X-MX-Participant":"claude"})
                        assert denied.status_code == 403
                        return
                except httpx2.ConnectError:
                    pass
                await asyncio.sleep(0.1)
        raise RuntimeError("Hub did not start")

    def crash():
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)

    try:
        await start(f"amqp://guest:guest@127.0.0.1:{free_port()}")
        async with connect(url, "claude") as claude:
            assert {t.name for t in (await claude.list_tools()).tools} == {
                "send", "receive", "reply", "history", "status", "mark_read"}
            request = dict(recipient="stephen", payload={"question":"Review this"},
                           idempotency_key=str(uuid.uuid4()))
            first = await call(claude, "send", **request)
            conv = first["conversation_id"]
            assert first["state"] == "accepted"
        bridge = Path(__file__).resolve().parents[1] / "conversation-hub" / "stdio_bridge.py"
        params = StdioServerParameters(command="python3", args=[str(bridge)],
                                       env={"MQ_HUB_URL": url, "MQ_HUB_PARTICIPANT": "claude"})
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as stdio:
            await stdio.initialize()
            assert (await call(stdio, "status", message_id=first["message_id"]))["state"] == "accepted"
        crash()  # Acknowledged by the hub while RabbitMQ was offline.
        await start(real_broker)
        async with AsyncExitStack() as stack:
            claude, other, stephen, gemini = [
                await stack.enter_async_context(connect(url, name))
                for name in ("claude","claude","stephen","gemini")
            ]
            retry = await asyncio.gather(call(claude, "send", **request), call(other, "send", **request))
            assert all(r["message_id"] == first["message_id"] for r in retry)
            await expect_error(claude, "send", **dict(request, payload="changed"))
            await expect_error(claude, "send", **dict(request, recipient="typo"))
            await expect_error(claude, "send", **request, sender="gemini")
            await expect_error(gemini, "reply", in_reply_to=first["message_id"], payload="no",
                               idempotency_key="unauthorized")
            page = await inbox(stephen, conv)
            assert [m["message_id"] for m in page["messages"]] == [first["message_id"]]
            child = await call(stephen, "send", recipient="gemini", parent_id=first["message_id"],
                               payload=["subquestion", 42], idempotency_key=str(uuid.uuid4()))
            assert (await inbox(gemini, conv))["messages"][0]["message_id"] == child["message_id"]
        crash()  # Recipient received the question. All MCP sessions end before the reply.
        await start(real_broker)
        async with AsyncExitStack() as stack:
            claude, other, stephen, gemini = [
                await stack.enter_async_context(connect(url, name))
                for name in ("claude","claude","stephen","gemini")
            ]
            await call(gemini, "reply", in_reply_to=child["message_id"], payload="subanswer",
                       idempotency_key=str(uuid.uuid4()))
            subanswer = (await inbox(stephen, conv, cursor=page["next_cursor"]))["messages"][0]
            assert subanswer["in_reply_to"] == child["message_id"]
            answer = await call(stephen, "reply", in_reply_to=first["message_id"], payload="final answer",
                                idempotency_key=str(uuid.uuid4()))
            for client in (claude, other):
                entries = (await inbox(client, conv))["messages"]
                assert [m["message_id"] for m in entries] == [answer["message_id"]]
                assert entries[0]["in_reply_to"] == first["message_id"]
            assert (await call(claude, "status", message_id=first["message_id"]))["state"] == "replied"
            await expect_error(gemini, "status", message_id=first["message_id"])
            history = (await call(stephen, "history", conversation_id=conv))["messages"]
            assert history[1]["parent_id"] == first["message_id"]
            assert len(history) == 4
            assert [m["payload"] for m in history] == [{"question":"Review this"}, ["subquestion",42],
                                                      "subanswer", "final answer"]
            assert len((await call(claude, "history", conversation_id=conv))["messages"]) == 2
            # Replay the same durable reference through an actual RabbitMQ publisher.
            # The CLI must not compete with the live Claude consumer.
            subprocess.run([
                os.environ.get("JAVA", "java"), "-jar", str(jar), "send", "--name", "claude",
                "--to", "stephen", "--type", "mq.hub.message.v1", "--body", first["message_id"],
                "--require-recipient"
            ], env=dict(env, MQ_BROKER_URL=real_broker, MQ_BROKER_EXCHANGE=prefix),
               check=True, stdout=log, stderr=log, timeout=15)
            # Duplicate calls arriving before either insert commits.
            concurrent = dict(request, idempotency_key=str(uuid.uuid4()), conversation_id=conv)
            receipts = await asyncio.gather(call(claude, "send", **concurrent), call(other, "send", **concurrent))
            assert receipts[0]["message_id"] == receipts[1]["message_id"]
            final = await inbox(stephen, conv, cursor=subanswer["cursor"])
            assert [m["message_id"] for m in final["messages"]] == [receipts[0]["message_id"]]
            ordered = []
            for value in ("one", "two", "three"):
                receipt = await call(other, "send", recipient="stephen", conversation_id=conv,
                                     idempotency_key=str(uuid.uuid4()), payload=value)
                ordered.append(receipt["message_id"])
            received = await inbox(stephen, conv, minimum=3, cursor=final["next_cursor"])
            assert [m["message_id"] for m in received["messages"]] == ordered
            assert (await call(other, "receive", conversation_id=conv, cursor=entries[0]["cursor"]))["messages"] == []
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from dispatcher import dispatch
        async with connect(url, "claude") as caller:
            received = asyncio.Event()
            marker = str(uuid.uuid4())
            handed_off = asyncio.Event()
            release = asyncio.Event()
            async def worker(msg):
                if msg["payload"] == marker:
                    handed_off.set()
                    await release.wait()
                return {"answer": msg["payload"]}
            async def resume(msg):
                if msg["payload"] == {"answer": marker}:
                    received.set()
            # Start with fresh cursors; old unread messages are intentionally replayable.
            task = asyncio.create_task(dispatch(url.removesuffix("/mcp"), {"claude": resume, "stephen": worker},
                                                temp / "checkpoints.sqlite", staged=True))
            try:
                await asyncio.sleep(1)
                asked = await call(caller, "send", recipient="stephen", payload=marker,
                                   reply_required=True, idempotency_key=marker)
                await asyncio.wait_for(handed_off.wait(), 15)
                assert (await call(caller, "status", message_id=asked["message_id"]))["state"] == "read"
                release.set()
                await asyncio.wait_for(received.wait(), 15)
                assert (await call(caller, "status", message_id=asked["message_id"]))["state"] == "replied"
                await expect_error(caller,"send",recipient="stephen",payload=marker,idempotency_key=marker)
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            offline_key = str(uuid.uuid4())
            offline = await call(caller, "send", recipient="stephen", payload=offline_key,
                                 reply_required=True, idempotency_key=offline_key)
            for _ in range(100):
                if (await call(caller, "status", message_id=offline["message_id"]))["state"] == "delivered":
                    break
                await asyncio.sleep(0.1)
            else:
                raise AssertionError("Offline recipient did not get durable delivery")
            caught_up = asyncio.Event()
            async def catch_reply(msg):
                if msg["in_reply_to"] == offline["message_id"]:
                    caught_up.set()
            resumed = asyncio.create_task(dispatch(url.removesuffix("/mcp"), {"claude": catch_reply, "stephen": worker},
                                                   temp / "checkpoints.sqlite", staged=True))
            try:
                await asyncio.wait_for(caught_up.wait(), 15)
            finally:
                resumed.cancel()
                try:
                    await resumed
                except asyncio.CancelledError:
                    pass
        if os.environ.get("MX_TEST_CHECKPOINT_DSN"):
            from checkpoint_recovery import verify_quarantine, verify_recovery
            await verify_recovery(url, temp, os.environ["MX_TEST_CHECKPOINT_DSN"])
            await verify_quarantine(url, temp, os.environ["MX_TEST_CHECKPOINT_DSN"])
        print("PASS: push wake-up, automatic required reply, sender resumption")
        print("PASS: discovery, participant selection, offline acceptance, two hard restarts, nested and late replies,"
              " independent sessions, scoped history, cursor resume, concurrent idempotency, duplicate AMQP delivery and per-inbox order")
    finally:
        crash()
        log.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(run(Path(directory)))
