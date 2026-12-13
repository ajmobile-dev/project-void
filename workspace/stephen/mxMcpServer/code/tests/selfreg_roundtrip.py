"""Self-registration acceptance test (mq-update.md §6 David 4). Runs against an already-running throwaway hub.

    MQ_SELFREG_URL=http://127.0.0.1:8767/mcp   the hub under test, started with
                                               MQ_HUB_IDLE_SECONDS=5 MQ_HUB_SWEEP_SECONDS=1 (both required)
    MQ_SELFREG_IDLE=5                          the idle limit the hub was started with
    MQ_SELFREG_QUEUE_CHECK="cmd {queue}"       optional: exits 0 if the RabbitMQ queue exists
    MQ_SELFREG_PREFIX=mx.chat.next.inbox.      the hub's queue prefix (with the check above)

Never point it at the live hub: it registers throwaway names and waits for them to be released."""
import asyncio
import os
import shlex
import subprocess
import uuid
from contextlib import asynccontextmanager

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = os.environ.get("MQ_SELFREG_URL", "http://127.0.0.1:8767/mcp")
IDLE = float(os.environ.get("MQ_SELFREG_IDLE", "5"))
TAKEN = "is taken. Please select another name."


@asynccontextmanager
async def connect(actor, key=None, by_path=False):
    headers = {} if by_path else {"X-MX-Participant": actor}
    if key:
        headers["X-MX-Key"] = key
    url = f"{URL}/{actor}" if by_path else URL
    async with (
        httpx2.AsyncClient(headers=headers, trust_env=False) as http,
        streamable_http_client(url, http_client=http) as (reader, writer),     # sends DELETE on exit
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        yield session


def text(result):
    return " ".join(getattr(c, "text", "") for c in result.content)


async def ok(session, tool, **args):
    result = await session.call_tool(tool, args)
    assert not result.is_error, (tool, text(result))
    return result.structured_content


async def fails(session, tool, expect, **args):
    result = await session.call_tool(tool, args)
    assert result.is_error and expect in text(result), (tool, expect, text(result))


async def names(session):
    rows = await ok(session, "participants")
    rows = rows.get("participants", rows) if isinstance(rows, dict) else rows
    return {r["name"] for r in rows}


async def wait_inbox(session, minimum=1):
    for _ in range(100):
        page = await ok(session, "receive", cursor=0)
        if len(page["messages"]) >= minimum:
            return page
        await asyncio.sleep(0.1)
    raise AssertionError("delivery deadline exceeded")


async def expect_stale(session):
    """A released or unknown session must get HTTP 404 (MCP spec), which the SDK raises, so clients re-initialize.
    Tolerates the older hub's tool error too, but never a success."""
    try:
        result = await asyncio.wait_for(session.call_tool("receive", {"cursor": 0}), 10)
    except Exception as exc:        # noqa: BLE001  the SDK turns the 404 into an error
        assert "404" in repr(exc) or "terminated" in repr(exc).lower() or "not found" in repr(exc).lower(), repr(exc)
        return
    assert result.is_error and "not registered" in text(result).lower(), text(result)
    print("  note: stale session answered with a tool error, not HTTP 404 (pre-fix hub)")


def queue_exists(name):
    check = os.environ.get("MQ_SELFREG_QUEUE_CHECK")
    if not check:
        return None
    queue = os.environ.get("MQ_SELFREG_PREFIX", "mx.chat.inbox.") + name
    return subprocess.run(shlex.split(check.format(queue=queue)), capture_output=True).returncode == 0


async def main():
    run = uuid.uuid4().hex[:6]
    alpha, beta, idle = f"t-alpha-{run}", f"t-beta-{run}", f"t-idle-{run}"
    key = uuid.uuid4().hex

    # 1. A first call registers; the name shows in participants(). Path form works too.
    async with connect(alpha) as a, connect(beta, key=key, by_path=True) as b1:
        assert alpha in await names(a) and beta in await names(b1)
        print("PASS first call registers (header and path)")

        # 2. Another session without the key: taken, on every tool. Wrong key: taken.
        async with connect(alpha) as intruder, connect(beta, key="wrong") as wrong:
            await fails(intruder, "receive", TAKEN, cursor=0)
            await fails(intruder, "send", TAKEN, recipient=beta, payload={"text": "x"},
                        idempotency_key=uuid.uuid4().hex)
            await fails(wrong, "participants", TAKEN)
        print("PASS second session told the name is taken")

        # 3. Same key joins the same holder: it sees what the first session receives.
        async with connect(beta, key=key) as b2:
            await ok(a, "send", recipient=beta, payload={"text": "hello beta"}, idempotency_key=f"k1-{run}")
            page = await wait_inbox(b2)
            assert page["messages"][0]["sender"] == alpha
            await ok(b1, "receive", cursor=0)
        print("PASS owner key joins a second session to the same name")

        # 4. Absent and invalid names.
        await fails(a, "send", "No participant named", recipient=f"nobody-{run}", payload={"text": "x"},
                    idempotency_key=uuid.uuid4().hex)
        print("PASS send to an absent name is refused")

        # 5. beta writes to alpha, then alpha's only session closes (DELETE): released at once.
        await ok(b1, "send", recipient=alpha, payload={"text": "for the old alpha"}, idempotency_key=f"k2-{run}")
        old_cursor = (await wait_inbox(a))["next_cursor"]
    async with connect(beta, key=key) as b3:        # beta's sessions closed too; beta was released with them
        assert alpha not in await names(b3), "DELETE did not release the name"
    print("PASS closing the last session releases the name")

    # 6. A new holder of alpha starts clean: no old inbox, no old sent history, old idempotency key reusable.
    async with connect(alpha) as a2:
        assert (await ok(a2, "receive", cursor=0))["messages"] == [], "new holder saw old messages"
        assert (await ok(a2, "receive", cursor=old_cursor))["messages"] == [], "old cursor still reads old messages"
        hist = await ok(a2, "history")
        rows = hist.get("messages", hist) if isinstance(hist, dict) else hist
        assert not rows, "new holder saw the old holder's history"
        async with connect(beta, key=key) as b4:
            await ok(a2, "send", recipient=beta, payload={"text": "again"}, idempotency_key=f"k1-{run}")
            page = await ok(b4, "receive", cursor=0)
            assert [m["payload"]["text"] for m in page["messages"]] in ([], ["again"])
            await ok(b4, "send", recipient=alpha, payload={"text": "to the new alpha"}, idempotency_key=f"k3-{run}")
            fresh = await wait_inbox(a2)
            assert [m["payload"]["text"] for m in fresh["messages"]] == ["to the new alpha"]
            assert fresh["messages"][0]["cursor"] > old_cursor, "cursor is not monotonic across incarnations"
            later = await ok(a2, "receive", cursor=old_cursor)      # the old cursor still reaches new deliveries
            assert [m["payload"]["text"] for m in later["messages"]] == ["to the new alpha"]
    print("PASS a new holder starts clean (inbox, history, idempotency keys) and the cursor stays monotonic")

    # 7. Idle release: the sweeper frees a name, deletes its queue, and its old session must re-initialize.
    async with connect(idle) as i1, connect(alpha) as watcher:
        assert idle in await names(watcher)
        assert queue_exists(idle) in (None, True)
        for _ in range(int(IDLE + 3)):              # the watcher stays active; only the idle client is silent
            await asyncio.sleep(1)
            await ok(watcher, "participants")
        assert idle not in await names(watcher), "idle name was not released"
        assert queue_exists(idle) in (None, False), "queue left behind after release"
        await expect_stale(i1)
    print("PASS idle names are released (and their queues deleted)" if os.environ.get("MQ_SELFREG_QUEUE_CHECK")
          else "PASS idle names are released (queue check skipped)")

    # 8. Invalid name.
    async with connect("amq.bad") as bad:
        await fails(bad, "participants", "is not a valid name")
    print("PASS invalid names are refused")
    print("ALL PASS. Restart check is manual: restart the hub, then any name registers again.")


if __name__ == "__main__":
    asyncio.run(main())
