"""Run only through the isolated 8767 forward with IDLE=5 and SWEEP=1. No model calls."""

import asyncio
import json
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dispatcher as d

ENDPOINT = "http://127.0.0.1:8767"


async def main():
    run = uuid.uuid4().hex[:12]
    actor = "worker-" + run
    started, departed = asyncio.Event(), asyncio.Event()
    calls = []

    async def handler(msg):
        calls.append(msg["payload"])
        if len(calls) == 1:
            raise d.ProviderUnavailable("intentional staging retry")
        if msg["payload"] == "slow":
            started.set()
            await departed.wait()
            await asyncio.sleep(8)
        return {"answer": msg["payload"]}

    async def ask(client, payload):
        return await d.call(
            client,
            "send",
            recipient=actor,
            payload=payload,
            idempotency_key=run + payload,
            reply_required=True,
        )

    async def registration(client):
        roster = (await d.call(client, "participants"))["participants"]
        return next(
            (row["registered_at"] for row in roster if row["name"] == actor), None
        )

    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(d, "KEEPALIVE_SECONDS", 1),
        patch.object(d, "backoff", return_value=0.1),
    ):
        async with (
            asyncio.timeout(40),
            d.Journal.open(Path(tmp) / "state", run) as journal,
            d.connect(ENDPOINT, "observer-" + run) as observer,
        ):
            worker = asyncio.create_task(
                d.run_actor(
                    ENDPOINT, run, actor, handler, journal, asyncio.Event(), None, True
                )
            )
            try:
                while not (initial := await registration(observer)):
                    await asyncio.sleep(0.2)
                async with d.connect(ENDPOINT, "sender-" + run) as sender:
                    first = await ask(sender, "slow")
                    while not started.is_set():
                        assert await registration(observer) == initial
                        await d.call(sender, "participants")
                        await asyncio.sleep(0.2)
                    second = await ask(observer, "next")
                departed.set()
                while True:
                    assert await registration(observer) == initial
                    state = await d.call(
                        observer, "status", message_id=second["message_id"]
                    )
                    if state["state"] == "replied":
                        break
                    await asyncio.sleep(0.5)
                (row,) = await journal.run(journal.failures, actor)
                assert row[0] == first["message_id"] and row[-1] == 1
                assert json.loads(row[5])["reply"] == {"answer": "slow"}
                assert calls == ["slow", "slow", "next"]
                print(
                    "PASS same registration, handler retry, long turn, departed sender quarantined, next reply"
                )
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
