"""One push listener for several named workers. Run directly for a free local demo."""
import argparse
import asyncio
import json
import logging
import os
import random
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import psycopg
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from checkpoints import DEFAULT_DSN, Journal, Primary


KEEPALIVE_SECONDS = 120     # a self-registering hub releases a name after 10 minutes without a request


def owner_headers(actor):
    """X-MX-Participant plus the owner key from ~/.config/mx-chat/<actor>.key, so the worker shares its name with
    the owner's other clients (mq-update.md §4.1a)."""
    headers = {"X-MX-Participant": actor}
    key_file = Path.home() / ".config" / "mx-chat" / f"{actor}.key"
    if key_file.is_file():
        headers["X-MX-Key"] = key_file.read_text().strip()
    return headers


@asynccontextmanager
async def connect(endpoint, actor):
    async with (
        httpx2.AsyncClient(headers=owner_headers(actor), trust_env=False) as http,
        streamable_http_client(endpoint + "/mcp", http_client=http) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        yield session


async def call(session, tool, **args):
    result = await session.call_tool(tool, args)
    if result.is_error:
        raise RuntimeError(f"{tool}: {result.content}")
    return result.structured_content


MAX_MESSAGE_ATTEMPTS = 3


class MessageRejected(ValueError):
    """The callback identified a failure specific to this message."""


class ProviderUnavailable(RuntimeError):
    """Processing should resume at the same cursor when the provider recovers."""


def backoff(failures):
    ceiling = min(300, 5 * 2 ** min(failures - 1, 6))
    return random.uniform(ceiling / 2, ceiling)


async def invoke_handler(actor, handler, msg, journal, primary):
    mid, position = msg["message_id"], msg["cursor"]
    failure = (await primary.failure(mid) if primary else await journal.run(journal.failure, actor, mid))
    attempts, retry_at, reason = failure or (0, 0, "")
    while attempts < MAX_MESSAGE_ATTEMPTS:
        if retry_at > time.time():
            await asyncio.sleep(retry_at - time.time())
        try:
            result = await handler(msg)
            if not msg["reply_required"]:
                return None, False
            payload = json.dumps(result, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
            if len(payload.encode("utf-8")) > 65536:
                raise MessageRejected("Reply exceeds the hub's payload limit")
            return payload, False
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            attempts += 1
            retry_at = time.time() + backoff(attempts)
            reason = f"{type(exc).__name__}: {exc}"[:512].replace(chr(0), "?").encode("utf-8", "replace").decode()
            details = (mid, position, attempts, retry_at, reason, json.dumps(msg))
            if primary:
                await primary.record_failure(*details)
            await journal.run(journal.record_failure, actor, *details)
    # The terminal record doubles as a durable pending error reply. It survives an ambiguous send.
    # A replacement worker may have read this record from PostgreSQL with a fresh local journal.
    await journal.run(journal.record_failure, actor, mid, position, attempts, retry_at, reason, json.dumps(msg))
    logging.warning("Quarantining %s for %s after %d attempts", mid, actor, attempts)
    return json.dumps({"error": "dispatcher_quarantined", "message_id": mid, "attempts": attempts}), True


async def drain_page(session, actor, handler, journal, primary, cursor, messages):
    for msg in messages:
        mid, position = msg["message_id"], msg["cursor"]
        if position <= cursor:
            raise RuntimeError("Inbox cursor did not advance")
        payload = None
        quarantine = False
        if msg["reply_required"]:
            payload = await journal.run(journal.answer, mid)
            if payload is None and primary:
                payload = await primary.answer(mid)
                if payload is not None:
                    await journal.run(journal.save, actor, mid, position, payload)
        if payload is None:
            await call(session, "mark_read", message_id=mid)
            payload, quarantine = await invoke_handler(actor, handler, msg, journal, primary)
            if msg["reply_required"] and not quarantine:
                await journal.run(journal.save, actor, mid, position, payload)
        if msg["reply_required"]:
            if primary and not quarantine:
                await primary.save(mid, position, payload)
            await call(session, "reply", in_reply_to=mid, payload=json.loads(payload),
                       idempotency_key="dispatcher-reply-" + mid)
        if primary:
            await primary.advance(cursor, position, mid, quarantine)
        await journal.run(journal.advance, actor, position, mid, quarantine)
        cursor = position
        if primary is None and await journal.run(journal.requested, actor):
            break  # Re-read the page at the last completed cursor after cutover.
    return cursor


async def run_actor(endpoint, hub, actor, handler, journal, wake, dsn, staged):
    if not staged:
        await journal.run(journal.request, actor)
    failures = 0
    previous_cursor = None
    while True:
        conn = None
        primary = None
        try:
            cursor = await journal.run(journal.cursor, actor)
            if cursor != previous_cursor:
                failures = 0
            previous_cursor = cursor
            # One session for the life of the worker: closing it between wakes would release the name.
            async with connect(endpoint, actor) as session:
                while True:
                    try:
                        await asyncio.wait_for(wake.wait(), KEEPALIVE_SECONDS)
                    except TimeoutError:
                        pass        # poll anyway: the receive below keeps the name alive
                    wake.clear()
                    while True:
                        if primary is None and await journal.run(journal.requested, actor):
                            # The legacy serial worker could only cache its first uncompleted message.
                            if await journal.run(journal.has_legacy_answers):
                                page = await call(session, "receive", cursor=cursor)
                                if page["messages"]:
                                    await journal.run(journal.identify_legacy, actor, page["messages"][0])
                            conn = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
                            primary = Primary(conn, hub, actor)
                            pending = await journal.run(journal.pending, actor)
                            records = await journal.run(journal.failures, actor)
                            local_cursor = cursor
                            cursor = await primary.attach(local_cursor, pending, records)
                            recovered = await primary.completed_failures(local_cursor, cursor) if cursor > local_cursor else ()
                            await journal.run(journal.advance, actor, cursor, None, False, recovered)
                            logging.info("PostgreSQL checkpoint active for %s at %s", actor, cursor)
                        page = await call(session, "receive", cursor=cursor)
                        if not page["messages"]:
                            failures = 0
                            break
                        cursor = await drain_page(session, actor, handler, journal, primary, cursor, page["messages"])
        except Exception:
            logging.exception("Worker %s will retry from its checkpoint", actor)
            failures += 1
            await asyncio.sleep(backoff(failures))
            wake.set()
        finally:
            if conn is not None:
                await conn.close()


async def wake_promoted(journal, wakes):
    waiting = set(wakes)
    while waiting:
        for actor in tuple(waiting):
            if await journal.run(journal.requested, actor):
                wakes[actor].set()
                waiting.remove(actor)
        if waiting:
            await asyncio.sleep(1)


async def dispatch(endpoint, handlers, checkpoint, *, dsn=None, hub=None, staged=False):
    """Consume each actor serially. PostgreSQL is primary unless an actor is staged."""
    endpoint = endpoint.rstrip("/")
    hub = hub or os.environ.get("MX_CHECKPOINT_HUB") or endpoint
    dsn = dsn or os.environ.get("MX_CHECKPOINT_DSN") or DEFAULT_DSN
    wakes = {actor: asyncio.Event() for actor in handlers}
    async with Journal.open(checkpoint, hub) as journal:
        async with asyncio.TaskGroup() as group:
            if staged:
                group.create_task(wake_promoted(journal, wakes))
            for actor in handlers:
                group.create_task(run_actor(endpoint, hub, actor, handlers[actor], journal, wakes[actor], dsn, staged))
            async with httpx2.AsyncClient(timeout=25, trust_env=False) as http:
                while True:
                    try:
                        async with http.stream("GET", endpoint + "/events") as stream:
                            stream.raise_for_status()
                            async for line in stream.aiter_lines():
                                if line == "data: inbox":
                                    for wake in wakes.values():
                                        wake.set()
                    except httpx2.HTTPError as exc:
                        logging.warning("Reconnecting wake-up stream: %s", exc)
                    await asyncio.sleep(1)


def demo_handler(actor):
    async def handle(message):
        print(f"{actor} received {message['kind']} from {message['sender']}: {message['payload']}", flush=True)
        return {"from": actor, "answer": message["payload"]}
    return handle


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8765")
    parser.add_argument("--checkpoint", default="mx-dispatcher.sqlite")
    parser.add_argument("--hub-id", default=os.environ.get("MX_CHECKPOINT_HUB"),
                        help="stable name for this inbox history (default: endpoint)")
    parser.add_argument("--stage", action="store_true", help="keep unpromoted actors on SQLite")
    parser.add_argument("--promote", action="store_true", help="request cutover in an existing local journal and exit")
    parser.add_argument("participants", nargs="+")
    options = parser.parse_args()
    if options.promote:
        if not Path(options.checkpoint).is_file():
            parser.error("--promote requires an existing checkpoint file")
        async def promote():
            async with Journal.open(options.checkpoint, options.hub_id or options.endpoint.rstrip("/")) as journal:
                for actor in options.participants:
                    await journal.run(journal.request, actor)
        asyncio.run(promote())
    else:
        asyncio.run(dispatch(options.endpoint, {p: demo_handler(p) for p in options.participants},
                             options.checkpoint, hub=options.hub_id, staged=options.stage))
