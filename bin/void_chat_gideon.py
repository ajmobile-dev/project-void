"""Window-owned wake listener for Gideon's pinned agy room conversation."""
import asyncio
import fcntl
import json
import logging
import os
from pathlib import Path
import signal
import time

import psycopg

from void_chat_wake import addressed

MAX_ATTEMPTS = 2
RECHECK_SECONDS = 15
log = logging.getLogger("void_chat.gideon")


async def invoke(agy, conversation, mid):
    prompt = (f"Andy addressed Gideon in void-chat message #{mid}. Use only void-chat tools. "
              f"Read #{mid} and reply once as Gideon with reply_to={mid}. "
              "Skip hidden or already answered messages. Take no action outside the room.")
    process = await asyncio.create_subprocess_exec(
        agy, "-p", prompt, "--conversation", conversation, "--output-format", "json",
        "--print-timeout", "90s", stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True)
    try:
        await asyncio.wait_for(process.wait(), timeout=100)
    finally:
        # A timed-out or cancelled CLI can have tool subprocesses of its own.
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()


class GideonWake:
    def __init__(self, room, state, agy=None):
        self.room = room
        self.path = state / "gideon-wake.json"
        self.pin = state / "gideon-conversation-id"
        self.agy = agy or str(Path.home() / ".local/bin/agy")
        self.progress = None

    def save(self, cursor, attempts=0, retry_at=0):
        progress = dict(cursor=cursor, attempts=attempts, retry_at=retry_at)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(progress))
        os.replace(tmp, self.path)
        self.progress = progress

    def status(self, text):
        if self.room.gideon_wake != text:
            self.room.gideon_wake = text
            self.room.publish("gideon.wake", {"text": text})

    def next_message(self, cursor):
        with self.room.store._tx() as db:
            return db.execute("""
                SELECT m.id, m.body, p.author AS parent, p.author_role AS parent_role,
                       coalesce(s.hidden, false) AS hidden,
                       EXISTS (SELECT FROM chat.messages r WHERE r.reply_to=m.id
                               AND r.author='gideon' AND r.author_role='ai') AS answered
                FROM chat.messages m LEFT JOIN chat.messages p ON p.id=m.reply_to
                LEFT JOIN chat.moderation_state_messages s ON s.message_id=m.id
                WHERE m.id > %s AND m.author='andy' AND m.author_role='human' AND m.via='web'
                ORDER BY m.id LIMIT 1
            """, (cursor,)).fetchone()

    async def step(self):
        if self.progress is None:
            if self.path.exists():
                self.progress = json.loads(self.path.read_text())
            else:
                self.save(await asyncio.to_thread(self.room.store.latest_id))
        cursor = self.progress["cursor"]
        row = await asyncio.to_thread(self.next_message, cursor)
        if not row:
            return
        mid = row["id"]
        if row["hidden"] or not addressed(row["body"], row["parent"], row["parent_role"], "gideon"):
            self.save(mid)
            return
        if row["answered"]:
            self.status(f"Gideon replied to #{mid}.")
            self.save(mid)
            return
        attempts = self.progress["attempts"]
        if time.time() < self.progress["retry_at"]:
            return
        if attempts >= MAX_ATTEMPTS:
            self.status(f"Gideon wake #{mid} failed after {attempts} attempts.")
            self.save(mid)
            return
        floor = await asyncio.to_thread(self.room.store.floor)
        mutes = await asyncio.to_thread(self.room.store.mutes)
        if floor["paused"] or "gideon" in mutes:
            self.status(f"Gideon is waiting for permission to speak on #{mid}.")
            return
        conversation = self.pin.read_text().strip() if self.pin.exists() else ""
        if not conversation:
            self.status(f"Gideon wake #{mid} is waiting for local conversation setup.")
            return
        # Record the attempt before launching so restarting cannot reset the spending limit.
        self.save(cursor, attempts + 1, time.time() + RECHECK_SECONDS)
        self.status(f"Waiting for Gideon’s reply to #{mid} (attempt {attempts + 1}).")
        try:
            await invoke(self.agy, conversation, mid)
        except (OSError, TimeoutError) as exc:
            log.warning("Wake #%s: %s", mid, type(exc).__name__)
        self.save(cursor, attempts + 1, time.time() + RECHECK_SECONDS)
        # The database reply, rather than the CLI exit status, confirms delivery.

    async def run(self):
        try:
            with self.path.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                while True:
                    try:
                        await self.step()
                    except psycopg.Error:
                        self.status("Gideon wake is waiting for the room database.")
                    await asyncio.sleep(2)
        except Exception:
            log.exception("Gideon wake listener stopped")
            self.status("Gideon wake listener is unavailable. Check the desktop server log.")
