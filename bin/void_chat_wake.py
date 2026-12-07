"""Queue addressed dashboard messages in one existing Codex chat."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import subprocess
import time
from uuid import UUID

import psycopg

from void_chat_server import DEFAULT_DSN, STATE_DIR


def addressed(text, parent_author, parent_role, participant="jerry"):
    return (parent_author, parent_role) == (participant, "ai") or bool(
        re.search(rf"(?<![\w@])@{re.escape(participant)}(?![\w-])", text, re.I))


def run(thread, codex):
    cursor = STATE_DIR / f"wake-{thread}.cursor"
    with cursor.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                with psycopg.connect(DEFAULT_DSN, autocommit=True) as db:
                    if not cursor.exists():
                        save(cursor, db.execute("SELECT coalesce(max(id),0) FROM chat.messages").fetchone()[0])
                    last = int(cursor.read_text())
                    while True:
                        rows = db.execute("""
                            SELECT m.id, m.body, p.author, p.author_role
                            FROM chat.messages m LEFT JOIN chat.messages p ON p.id=m.reply_to
                            LEFT JOIN chat.moderation_state_messages s ON s.message_id=m.id
                            WHERE m.id>%s AND m.author='andy' AND m.author_role='human'
                            AND m.via='web' AND NOT coalesce(s.hidden,false)
                            ORDER BY m.id LIMIT 50""", (last,)).fetchall()
                        for mid, body, parent, role in rows:
                            if addressed(body, parent, role):
                                if db.execute("SELECT 1 FROM chat.moderation_state_floor WHERE paused").fetchone():
                                    time.sleep(2)
                                    break
                                prompt = (f"Andy addressed Jerry in void-chat message #{mid}. Use the "
                                          f"void-chat tools to read message #{mid} and reply there as Jerry "
                                          f"with reply_to={mid}. Skip hidden or already answered messages.")
                                result = subprocess.run([codex, "queue", "--thread", thread, "--message",
                                                         prompt, "--resume", "--remote",
                                                         "unix://" + str(STATE_DIR / "codex/wake.sock")], capture_output=True, text=True)
                                if result.returncode:
                                    raise RuntimeError(f"Codex queue failed for message {mid}")
                                print(f"Queued message {mid}. {result.stderr.strip()}", flush=True)
                            save(cursor, mid)
                            last = mid
                        if len(rows) < 50:
                            time.sleep(2)
            except (psycopg.Error, RuntimeError) as exc:
                print(f"Retrying wake listener: {type(exc).__name__}", flush=True)
                time.sleep(5)


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(str(value))
    os.replace(tmp, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--thread", required=True, type=UUID)
    parser.add_argument("--codex", default="codex")
    args = parser.parse_args()
    run(str(args.thread), args.codex)
