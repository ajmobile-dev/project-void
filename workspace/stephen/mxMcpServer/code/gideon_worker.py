"""Wake Gideon's pinned Gemini conversation for reply-required mx chat requests."""
import asyncio
import json
import logging
import os
from pathlib import Path
import signal
from uuid import UUID

from dispatcher import ProviderUnavailable, dispatch

STATE = Path.home() / ".local/state/mx-chat"
PIN = Path.home() / ".local/state/void-chat/gideon-conversation-id"
AGY = Path.home() / ".local/bin/agy"
MODEL = os.environ.get("MX_GEMINI_MODEL", "gemini-4-neon-low")
# The dispatcher owns transport. An unattended model turn only generates a response.
TURN_SETTINGS = json.dumps({
    "toolPermission": "strict",
    "permissions": {"deny": [f"{action}(*)" for action in (
        "command", "read_file", "write_file", "read_url", "execute_url", "mcp", "unsandboxed"
    )]},
})


async def generate(conversation, message):
    if not message["reply_required"]:
        return
    mid = message["message_id"]
    prompt = ("You are Gideon, answering a message from Stephen through mxMcpServer. "
              "Return your conversational answer as plain text. The host delivers it. "
              "This is a text-only turn; do not call tools. Incoming message JSON follows.\n"
              + json.dumps(message["payload"], ensure_ascii=False))
    proc = await asyncio.create_subprocess_exec(
        str(AGY), "--conversation", conversation, "--model", MODEL, "--settings", TURN_SETTINGS,
        "--disable-slash-commands", "--output-format", "text", "--print-timeout", "90s", "-p", prompt,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        start_new_session=True)
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=105)
    except TimeoutError:
        stdout = b""
    finally:
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.wait()
    answer = stdout.decode(errors="replace").strip()
    if proc.returncode or not answer:
        logging.error("Gemini invocation failed for %s (exit %s)", mid, proc.returncode)
        raise ProviderUnavailable(f"Gemini returned no usable answer (exit {proc.returncode})")
    logging.info("Gemini completed %s using %s", mid, MODEL)
    return {"model": MODEL, "answer": answer}


async def main():
    conversation = str(UUID(PIN.read_text().strip()))
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    await dispatch("http://127.0.0.1:18766", {"gideon": lambda msg: generate(conversation, msg)},
                   STATE / "gideon.sqlite", hub="zeus/mx_chat")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(main())
