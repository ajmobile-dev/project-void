"""Check ordered retries, quarantine and stdio framing without invoking a model."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dispatcher as d


class Failures(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, primary_enabled):
        hub, actor = str(uuid.uuid4()), "test"
        old, new = str(uuid.uuid4()), str(uuid.uuid4())

        def message(mid, cursor):
            return {
                "message_id": mid,
                "cursor": cursor,
                "reply_required": True,
                "payload": mid,
            }

        page = [message(old, 7), message(new, 12)]
        calls, replies = [], []

        async def handler(msg):
            mid = msg["message_id"]
            calls.append(mid)
            if mid == old:
                if len(calls) == 2:
                    raise d.ProviderUnavailable("temporary provider failure")
                raise d.MessageRejected("bad shape")
            return "ok"

        async def transport(_, tool, **kwargs):
            if tool == "reply":
                replies.append(kwargs)
                if len(replies) == 1:
                    raise OSError("lost acknowledgment")

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(d, "call", transport),
            patch.object(d, "backoff", return_value=0),
        ):
            path = Path(temp) / "state.sqlite"
            conn = None
            primary = None
            if primary_enabled:
                conn = await psycopg.AsyncConnection.connect(
                    os.environ["MX_TEST_CHECKPOINT_DSN"], autocommit=True
                )
                primary = d.Primary(conn, hub, actor)
                await primary.attach(0, [])
            try:
                async with d.Journal.open(path, hub) as j:
                    with self.assertRaises(d.ProviderUnavailable):
                        await d.drain_page(None, actor, handler, j, primary, 0, page)
                    self.assertEqual(await j.run(j.cursor, actor), 0)
                    self.assertEqual((await j.run(j.failure, actor, old))[0], 1)
                async with d.Journal.open(path, hub) as j:
                    with self.assertRaises(OSError):
                        await d.drain_page(None, actor, handler, j, primary, 0, page)
                    self.assertEqual(await j.run(j.cursor, actor), 0)
                if primary_enabled:
                    path = Path(temp) / "replacement.sqlite"
                async with d.Journal.open(path, hub) as j:
                    self.assertEqual(
                        await d.drain_page(None, actor, handler, j, primary, 0, page),
                        12,
                    )
                    records = await j.run(j.failures, actor)
                    self.assertEqual(len(records), 1)
                    self.assertEqual(
                        (records[0][0], records[0][2], records[0][-1]), (old, 3, 1)
                    )
                    self.assertEqual(json.loads(records[0][5]), page[0])
                self.assertEqual(calls, [old, old, old, old, new])
                self.assertEqual(replies[0], replies[1])
                self.assertEqual(
                    replies[1]["payload"]["error"], "dispatcher_quarantined"
                )
                self.assertEqual(replies[2]["payload"], "ok")
                if primary_enabled:
                    row = await conn.execute(
                        "SELECT attempts,quarantined FROM void.dispatcher_failure WHERE hub=%s",
                        (hub,),
                    )
                    self.assertEqual(await row.fetchall(), [(3, True)])
                    recovered = await primary.completed_failures(0, 12)
                    async with d.Journal.open(Path(temp) / "mirror.sqlite", hub) as mirror:
                        await mirror.run(mirror.advance, actor, 12, None, False, recovered)
                        row, = await mirror.run(mirror.failures, actor)
                        self.assertEqual((row[0], row[-1]), (old, 1))
            finally:
                if conn:
                    await conn.close()

    async def test_sqlite(self):
        await self.exercise(False)

    @unittest.skipUnless(
        os.getenv("MX_TEST_CHECKPOINT_DSN"), "requires disposable PostgreSQL"
    )
    async def test_postgres_replacement(self):
        await self.exercise(True)

    def test_outage_backoff(self):
        with patch.object(d.random, "uniform", side_effect=lambda low, high: high):
            self.assertEqual(
                [d.backoff(i) for i in (1, 2, 3, 8, 200)], [5, 10, 20, 300, 300]
            )


class Framing(unittest.TestCase):
    def test_unexpected_content_then_json(self):
        media = iter(
            ["text/event-stream", "text/html", None, "Application/JSON; charset=UTF-8"]
        )

        class Server(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                self.send_response(200)
                value = next(media)
                if value:
                    self.send_header("Content-Type", value)
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {"jsonrpc": "2.0", "id": request["id"], "result": {}}
                    ).encode()
                )

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Server) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                frames = "".join(
                    json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/list"})
                    + "\n"
                    for i in range(4)
                )
                p = subprocess.run(
                    [
                        sys.executable,
                        str(
                            Path(d.__file__).parent / "conversation-hub/stdio_bridge.py"
                        ),
                    ],
                    env=dict(
                        os.environ,
                        MQ_HUB_PARTICIPANT="test",
                        MQ_HUB_URL=f"http://127.0.0.1:{server.server_port}/mcp",
                    ),
                    input=frames,
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=5,
                )
                responses = list(map(json.loads, p.stdout.splitlines()))
                self.assertEqual([r["id"] for r in responses], list(range(4)))
                for response in responses[:3]:
                    self.assertIn(
                        "expected application/json", response["error"]["message"]
                    )
                self.assertIn("result", responses[3])
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
