"""Dispatcher checkpoint storage. Each actor has one serial consumer."""
import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager


DEFAULT_DSN = "host=zeus port=5432 dbname=void user=void connect_timeout=5"


class Journal:
    """Serialize all SQLite work, including opening the connection, on one thread."""

    async def run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.thread, fn, *args)

    @classmethod
    @asynccontextmanager
    async def open(cls, path, hub):
        self = cls()
        with ThreadPoolExecutor(max_workers=1) as self.thread:
            self.db = await self.run(sqlite3.connect, path)
            try:
                await self.run(self.initialize, hub)
                yield self
            finally:
                await self.run(self.db.close)

    def initialize(self, hub):
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS journal_hub (id INTEGER PRIMARY KEY CHECK(id=1), hub TEXT NOT NULL)")
            self.db.execute("INSERT OR IGNORE INTO journal_hub VALUES (1, ?)", (hub,))
            if self.db.execute("SELECT hub FROM journal_hub").fetchone()[0] != hub:
                raise ValueError("Checkpoint file belongs to another hub")
            self.db.execute("CREATE TABLE IF NOT EXISTS position(actor TEXT PRIMARY KEY, cursor INTEGER NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS answer(id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(answer)")}
            if "actor" not in columns:
                self.db.execute("ALTER TABLE answer ADD COLUMN actor TEXT")
            if "cursor" not in columns:
                self.db.execute("ALTER TABLE answer ADD COLUMN cursor INTEGER")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS failure(
                    actor TEXT, id TEXT, cursor INTEGER NOT NULL, attempts INTEGER NOT NULL,
                    retry_at REAL NOT NULL, reason TEXT NOT NULL, message TEXT NOT NULL,
                    quarantined INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(actor,id))""")
            self.db.execute("CREATE TABLE IF NOT EXISTS promote(actor TEXT PRIMARY KEY)")

    def request(self, actor):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO promote VALUES (?)", (actor,))

    def requested(self, actor):
        return self.db.execute("SELECT 1 FROM promote WHERE actor=?", (actor,)).fetchone() is not None

    def cursor(self, actor):
        row = self.db.execute("SELECT cursor FROM position WHERE actor=?", (actor,)).fetchone()
        return row[0] if row else 0

    def pending(self, actor):
        return self.db.execute("SELECT id,cursor,payload FROM answer WHERE actor=?", (actor,)).fetchall()

    def has_legacy_answers(self):
        return self.db.execute("SELECT 1 FROM answer WHERE actor IS NULL LIMIT 1").fetchone() is not None

    def identify_legacy(self, actor, msg):
        with self.db:
            self.db.execute("UPDATE answer SET actor=?, cursor=? WHERE id=? AND actor IS NULL",
                            (actor, msg["cursor"], msg["message_id"]))

    def answer(self, mid):
        row = self.db.execute("SELECT payload FROM answer WHERE id=?", (mid,)).fetchone()
        return row[0] if row else None

    def save(self, actor, mid, cursor, payload):
        with self.db:
            self.db.execute("INSERT INTO answer(id,payload,actor,cursor) VALUES(?,?,?,?)",
                            (mid, payload, actor, cursor))

    def failure(self, actor, mid):
        return self.db.execute("SELECT attempts,retry_at,reason FROM failure WHERE actor=? AND id=?",
                               (actor, mid)).fetchone()

    def failures(self, actor):
        return self.db.execute("""
            SELECT id,cursor,attempts,retry_at,reason,message,quarantined
            FROM failure WHERE actor=?""", (actor,)).fetchall()

    def record_failure(self, actor, mid, position, attempts, retry_at, reason, message):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO failure VALUES(?,?,?,?,?,?,?,0)",
                            (actor, mid, position, attempts, retry_at, reason, message))

    def advance(self, actor, cursor, mid=None, quarantine=False, recovered=()):
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO failure VALUES(?,?,?,?,?,?,?,1)", recovered)
            if quarantine:
                updated = self.db.execute("UPDATE failure SET quarantined=1 WHERE actor=? AND id=?", (actor, mid))
                if updated.rowcount != 1:
                    raise RuntimeError("Missing local quarantine record")
            self.db.execute("DELETE FROM failure WHERE actor=? AND cursor<=? AND quarantined=0", (actor, cursor))
            self.db.execute("INSERT OR REPLACE INTO position VALUES(?,?)", (actor, cursor))
            self.db.execute("DELETE FROM answer WHERE actor=? AND cursor<=?", (actor, cursor))
            if mid is not None:  # Legacy SQLite records may still have no actor.
                self.db.execute("DELETE FROM answer WHERE id=?", (mid,))


class Primary:
    def __init__(self, conn, hub, actor):
        self.conn = conn
        self.key = (hub, actor)

    async def attach(self, local_cursor, pending, failures=()):
        async with self.conn.transaction():
            await self.conn.execute("""
                INSERT INTO void.dispatcher_position VALUES (%s,%s,%s)
                ON CONFLICT DO NOTHING""", (*self.key, local_cursor))
            row = await self.conn.execute("""
                SELECT cursor FROM void.dispatcher_position WHERE hub=%s AND actor=%s FOR UPDATE""", self.key)
            cursor, = await row.fetchone()
            if cursor < local_cursor:
                raise RuntimeError("SQLite cursor ahead of existing primary; verify hub identity and single ownership")
            for mid, position, attempts, retry_at, reason, message, quarantined in failures:
                if quarantined or position > cursor:
                    await self.conn.execute("""
                        INSERT INTO void.dispatcher_failure VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                        ON CONFLICT DO NOTHING""", (*self.key, mid, position, attempts, retry_at, reason,
                                                    message, bool(quarantined)))
            for mid, position, payload in pending:
                if position > cursor:
                    await self.save(mid, position, payload)
        return cursor

    async def answer(self, mid):
        row = await self.conn.execute("""
            SELECT payload::text FROM void.dispatcher_answer
            WHERE hub=%s AND actor=%s AND message_id=%s""", (*self.key, mid))
        found = await row.fetchone()
        return found[0] if found else None

    async def save(self, mid, cursor, payload):
        result = await self.conn.execute("""
            INSERT INTO void.dispatcher_answer AS a (hub,actor,message_id,cursor,payload)
            VALUES (%s,%s,%s,%s,%s::jsonb)
            ON CONFLICT (hub,actor,message_id) DO UPDATE SET payload=a.payload
            WHERE a.cursor=excluded.cursor AND a.payload=excluded.payload""", (*self.key, mid, cursor, payload))
        if result.rowcount != 1:
            raise RuntimeError("Conflicting pending answers for the same message")

    async def completed_failures(self, after, through):
        rows = await self.conn.execute("""
            SELECT actor,message_id::text,cursor,attempts,retry_at,reason,message::text
            FROM void.dispatcher_failure WHERE hub=%s AND actor=%s AND quarantined
            AND cursor>%s AND cursor<=%s""", (*self.key, after, through))
        return await rows.fetchall()

    async def failure(self, mid):
        row = await self.conn.execute("""
            SELECT attempts,retry_at,reason FROM void.dispatcher_failure
            WHERE hub=%s AND actor=%s AND message_id=%s""", (*self.key, mid))
        return await row.fetchone()

    async def record_failure(self, mid, position, attempts, retry_at, reason, message):
        await self.conn.execute("""
            INSERT INTO void.dispatcher_failure AS f
                (hub,actor,message_id,cursor,attempts,retry_at,reason,message)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
            ON CONFLICT (hub,actor,message_id) DO UPDATE SET attempts=excluded.attempts,
                retry_at=excluded.retry_at, reason=excluded.reason
            WHERE NOT f.quarantined""", (*self.key, mid, position, attempts, retry_at, reason, message))

    async def advance(self, previous, cursor, mid, quarantine=False):
        async with self.conn.transaction():
            result = await self.conn.execute("""
                UPDATE void.dispatcher_position SET cursor=%s
                WHERE hub=%s AND actor=%s AND cursor=%s""", (cursor, *self.key, previous))
            if result.rowcount != 1:
                raise RuntimeError("Primary cursor changed during processing; check for a second dispatcher")
            if quarantine:
                updated = await self.conn.execute("""
                    UPDATE void.dispatcher_failure SET quarantined=true
                    WHERE hub=%s AND actor=%s AND message_id=%s""", (*self.key, mid))
                if updated.rowcount != 1:
                    raise RuntimeError("Missing primary quarantine record")
            else:
                await self.conn.execute("""
                    DELETE FROM void.dispatcher_failure WHERE hub=%s AND actor=%s AND message_id=%s
                    AND NOT quarantined""", (*self.key, mid))
            await self.conn.execute("""
                DELETE FROM void.dispatcher_answer WHERE hub=%s AND actor=%s AND message_id=%s""", (*self.key, mid))
