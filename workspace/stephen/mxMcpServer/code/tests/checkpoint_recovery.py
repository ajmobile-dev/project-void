"""Fault injection against the real hub and a dedicated checkpoint database."""
import asyncio
import sqlite3
import sys
import uuid
from contextlib import suppress
from unittest.mock import patch

import psycopg
from psycopg.conninfo import make_conninfo

import dispatcher


async def stop(task):
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def until(check):
    async with asyncio.timeout(20):
        while not await check():
            await asyncio.sleep(0.05)


async def verify_recovery(url, temp, dsn):
    hub = "test-" + uuid.uuid4().hex
    app = "mx-" + uuid.uuid4().hex
    worker_dsn = make_conninfo(dsn, application_name=app)
    journal = temp / "legacy.sqlite"
    calls = []
    observer_received = asyncio.Event()
    endpoint = url.removesuffix("/mcp")
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin,
        dispatcher.connect(endpoint, "claude") as caller,
    ):
        async def ask(payload):
            return await dispatcher.call(caller, "send", recipient="probe", payload=payload,
                                         reply_required=True, idempotency_key=str(uuid.uuid4()))

        async def has_reply(request):
            status = await dispatcher.call(caller, "status", message_id=request["message_id"])
            return status["state"] == "replied"

        async def completed(mid):
            row = await admin.execute("""
                SELECT cursor FROM void.dispatcher_position WHERE hub=%s AND actor='probe'""", (hub,))
            result = await row.fetchone()
            async with dispatcher.connect(endpoint, "probe") as probe:
                inbox = await dispatcher.call(probe, "receive", cursor=0)
            cursor = next(m["cursor"] for m in inbox["messages"] if m["message_id"] == mid)
            return result and result[0] >= cursor

        async def probe(msg):
            calls.append(msg["message_id"])
            if msg["payload"] == "database disconnect":
                row = await admin.execute("""
                    SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name=%s""", (app,))
                assert await row.fetchall() == [(True,)]
            return {"answer": msg["payload"]}

        async def observer(msg):
            observer_received.set()

        def launch(path):
            return asyncio.create_task(dispatcher.dispatch(endpoint, {"probe": probe, "observer": observer},
                                                           path, dsn=worker_dsn, hub=hub, staged=True))

        legacy = await ask("legacy")
        db = sqlite3.connect(journal)
        db.executescript("""
            CREATE TABLE position(actor TEXT PRIMARY KEY,cursor INTEGER NOT NULL);
            CREATE TABLE answer(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
        """)
        with db:
            db.execute("INSERT INTO answer VALUES(?,?)", (legacy["message_id"], '"legacy answer"'))
        db.close()

        async def promote(path, actor="probe"):
            proc = await asyncio.create_subprocess_exec(
                sys.executable, dispatcher.__file__, "--checkpoint", str(path),
                "--hub-id", hub, "--promote", actor)
            assert await proc.wait() == 0

        # Hold the import transaction while an unrelated staged actor receives a message.
        await promote(journal)
        async with admin.transaction():
            await admin.execute("LOCK TABLE void.dispatcher_position IN ACCESS EXCLUSIVE MODE")
            task = launch(journal)
            try:
                async def waiting_for_lock():
                    row = await admin.execute("""
                        SELECT count(*) FROM pg_stat_activity
                        WHERE application_name=%s AND wait_event_type='Lock'""", (app,))
                    await admin.execute("SELECT pg_stat_clear_snapshot()")
                    return (await row.fetchone())[0] == 1
                await until(waiting_for_lock)
                await dispatcher.call(caller, "send", recipient="observer", payload="still running",
                                      idempotency_key=str(uuid.uuid4()))
                await asyncio.wait_for(observer_received.wait(), 10)
            except BaseException:
                await stop(task)
                raise
        try:
            await until(lambda: has_reply(legacy))
            assert not calls
            outage = await ask("database disconnect")
            async def cached_locally():
                db = sqlite3.connect(journal)
                try:
                    return db.execute("SELECT payload FROM answer WHERE id=?", (outage["message_id"],)).fetchone()
                finally:
                    db.close()
            await until(cached_locally)
        finally:
            await stop(task)

        task = launch(journal)
        try:
            await until(lambda: has_reply(outage))
            await until(lambda: completed(outage["message_id"]))
            assert calls == [outage["message_id"]]

            await promote(journal, "observer")
            async def observer_promoted():
                row = await admin.execute("""
                    SELECT cursor FROM void.dispatcher_position WHERE hub=%s AND actor='observer'""", (hub,))
                found = await row.fetchone()
                return found and found[0] > 0
            await until(observer_promoted)

            # Lose the reply acknowledgment, then resume on a new host with an empty journal.
            accepted = asyncio.Event()
            original = dispatcher.call
            async def lose_ack(session, name, **kwargs):
                result = await original(session, name, **kwargs)
                if name == "reply":
                    accepted.set()
                    await asyncio.Future()
                return result
            with patch.object(dispatcher, "call", lose_ack):
                lost_ack = await ask("lost acknowledgment")
                await asyncio.wait_for(accepted.wait(), 10)
        finally:
            await stop(task)
        replacement = temp / "replacement.sqlite"
        task = asyncio.create_task(dispatcher.dispatch(endpoint, {"probe": probe}, replacement,
                                                       dsn=worker_dsn, hub=hub))
        try:
            await until(lambda: completed(lost_ack["message_id"]))
            await until(lambda: has_reply(lost_ack))
            for request in (legacy, outage, lost_ack):
                history = await dispatcher.call(caller, "history", conversation_id=request["conversation_id"])
                replies = [m for m in history["messages"] if m["in_reply_to"] == request["message_id"]]
                assert len(replies) == 1
                if request == legacy:
                    assert replies[0]["payload"] == "legacy answer"
            assert calls == [outage["message_id"], lost_ack["message_id"]]
            row = await admin.execute("SELECT count(*) FROM void.dispatcher_answer WHERE hub=%s", (hub,))
            assert (await row.fetchone())[0] == 0
        finally:
            await stop(task)
    print("PASS: legacy cutover, independent actor during blocked import, database disconnect, "
          "SQLite restart recovery, replacement worker after lost reply acknowledgment")


async def verify_quarantine(url, temp, dsn):
    endpoint = url.removesuffix("/mcp")
    namespace = "test-quarantine-" + uuid.uuid4().hex
    calls = []
    async def reject_bad(msg):
        calls.append(msg["payload"])
        if msg["payload"] == "bad":
            raise dispatcher.MessageRejected("invalid input")
        return "ok"

    async with dispatcher.connect(endpoint, "claude") as caller:
        requests = []
        for payload in ("bad", "good"):
            requests.append(await dispatcher.call(caller, "send", recipient="fault", payload=payload,
                                                  reply_required=True, idempotency_key=str(uuid.uuid4())))
        with patch.object(dispatcher, "backoff", return_value=0.1):
            task = asyncio.create_task(dispatcher.dispatch(endpoint, {"fault": reject_bad}, temp/"fault.sqlite",
                                                           hub=namespace, dsn=dsn))
            try:
                async def replied():
                    status = await dispatcher.call(caller, "status", message_id=requests[1]["message_id"])
                    return status["state"] == "replied"
                await until(replied)
                assert calls == ["bad", "bad", "bad", "good"]
                for request, expected in zip(requests, ("dispatcher_quarantined", "ok")):
                    history = await dispatcher.call(caller, "history", conversation_id=request["conversation_id"])
                    replies = [m["payload"] for m in history["messages"] if m["in_reply_to"] == request["message_id"]]
                    assert len(replies) == 1
                    value = replies[0]
                    assert (value["error"] if isinstance(value, dict) else value) == expected
            finally:
                await stop(task)
    print("PASS: poison request returned one correlated failure and the next request received its answer")
