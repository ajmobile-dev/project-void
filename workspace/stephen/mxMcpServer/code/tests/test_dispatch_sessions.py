"""Dispatcher lifetime tests. No agent or live hub required."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_REQUEST

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dispatcher as d


def result(data=None, error=None):
    return SimpleNamespace(
        is_error=bool(error),
        content=[SimpleNamespace(text=error)],
        structured_content=data,
    )


class Worker(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, dsn=None):
        hub = str(uuid.uuid4())
        actor = "worker"
        messages = [
            {"cursor": i, "message_id": str(uuid.uuid4()), "reply_required": True}
            for i in (1, 2, 3)
        ]
        calls, replies, sessions = [], [], []
        pinged, turn, done = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Session:
            pings = 0
            closed = False

            async def send_ping(self):
                if turn.is_set():
                    self.pings += 1
                    if self.pings == 1:
                        raise TimeoutError("one missed ping")
                    pinged.set()

            async def call_tool(self, name, args):
                if name == "receive":
                    if args["cursor"] == 3:
                        done.set()
                    return result({"messages": messages[args["cursor"] :]})
                if name == "reply":
                    replies.append(args)
                    if len(replies) == 1:
                        raise OSError("lost ack")
                    if args["in_reply_to"] == messages[1]["message_id"]:
                        return result(error="No participant named 'gone' is connected.")
                return result({})

        @asynccontextmanager
        async def connect(*_):
            session = Session()
            sessions.append(session)
            try:
                yield session
            finally:
                session.closed = True

        async def handler(msg):
            calls.append(msg["cursor"])
            if len(calls) == 1:
                raise d.ProviderUnavailable("temporary")
            if len(calls) == 2:
                raise RuntimeError("unknown handler error")
            if msg["cursor"] == 3:
                turn.set()
                await pinged.wait()
            return {"answer": msg["cursor"]}

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(d, "connect", connect),
            patch.object(d, "KEEPALIVE_SECONDS", 0.01),
            patch.object(d, "backoff", return_value=0.001),
        ):
            async with d.Journal.open(Path(tmp) / "state", hub) as journal:
                worker = asyncio.create_task(
                    d.run_actor(
                        "unused",
                        hub,
                        actor,
                        handler,
                        journal,
                        asyncio.Event(),
                        dsn,
                        dsn is None,
                    )
                )
                try:
                    await asyncio.wait_for(done.wait(), 6)
                    self.assertEqual(len(sessions), 1)
                    self.assertFalse(sessions[0].closed)
                    self.assertGreaterEqual(sessions[0].pings, 2)
                    self.assertEqual(calls, [1, 1, 1, 2, 3])
                    self.assertEqual(replies[0], replies[1])
                    self.assertEqual(len(replies), 4)
                    self.assertEqual(await journal.run(journal.cursor, actor), 3)
                    (row,) = await journal.run(journal.failures, actor)
                    self.assertEqual(row[-1], 1)
                    self.assertEqual(
                        json.loads(row[5]),
                        {"request": messages[1], "reply": {"answer": 2}},
                    )
                    if dsn:
                        async with await psycopg.AsyncConnection.connect(dsn) as db:
                            records = await d.Primary(
                                db, hub, actor
                            ).completed_failures(0, 3)
                            self.assertEqual(len(records), 1)
                            self.assertEqual(
                                json.loads(records[0][-1]), json.loads(row[5])
                            )
                finally:
                    worker.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await worker
                self.assertTrue(sessions[0].closed)
                count = sessions[0].pings
                await asyncio.sleep(0.03)
                self.assertEqual(count, sessions[0].pings)

    async def test_same_session(self):
        await self.exercise()

    @unittest.skipUnless(
        os.getenv("MX_TEST_CHECKPOINT_DSN"), "requires disposable PostgreSQL"
    )
    async def test_same_session_postgres(self):
        await self.exercise(os.environ["MX_TEST_CHECKPOINT_DSN"])

    async def test_sdk_404_reconnects(self):
        connected = []
        received = asyncio.Event()

        class Session:
            async def call_tool(self, name, args):
                if len(connected) == 1:
                    raise MCPError(INVALID_REQUEST, "Session terminated")
                received.set()
                return result({"messages": []})

        @asynccontextmanager
        async def connect(*_):
            connected.append(Session())
            yield connected[-1]

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(d, "connect", connect),
            patch.object(d, "backoff", return_value=0.001),
        ):
            async with d.Journal.open(Path(tmp) / "state", "hub") as j:
                task = asyncio.create_task(
                    d.run_actor(
                        "unused", "hub", "worker", None, j, asyncio.Event(), None, True
                    )
                )
                try:
                    await asyncio.wait_for(received.wait(), 2)
                    self.assertEqual(len(connected), 2)
                finally:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
