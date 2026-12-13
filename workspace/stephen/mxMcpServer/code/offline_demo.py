"""Send from mobile, start the local model worker, and verify its reply through Zeus."""
import argparse
import asyncio
import os
import sqlite3
import subprocess
import tempfile
import uuid
from contextlib import closing, contextmanager, suppress
from pathlib import Path

from dispatcher import call, connect, dispatch

ROOT = Path(__file__).resolve().parent
JOURNAL = ROOT / "mx-offline-demo.sqlite"
MODEL = Path("/python/archived_11282026/LMStudio.config/models/lmstudio-community/"
             "Llama-3.2-1B-Instruct-GGUF/Llama-3.2-1B-Instruct-Q8_0.gguf")
ENDPOINT = "http://127.0.0.1:18765"
ACTOR = "demo-worker"


@contextmanager
def tunnel():
    with tempfile.TemporaryDirectory() as directory:
        ssh = ["ssh", "-S", directory + "/control"]
        subprocess.run([*ssh, "-M", "-fNT", "-o", "ExitOnForwardFailure=yes", "-o", "BatchMode=yes",
                        "-L", "127.0.0.1:18765:127.0.0.1:8765", "python@zeus"], check=True)
        try:
            yield
        finally:
            subprocess.run([*ssh, "-O", "exit", "python@zeus"], stderr=subprocess.DEVNULL)


def infer(model_path, question):
    from llama_cpp import Llama
    with closing(Llama(model_path=str(model_path), n_ctx=2048, n_threads=4, n_gpu_layers=0, verbose=False)) as model:
        result = model.create_chat_completion(messages=[
            {"role": "system", "content": "Answer the question in one short sentence."},
            {"role": "user", "content": question},
        ], max_tokens=96, temperature=0.2)
    answer = result["choices"][0]["message"]["content"].strip()
    if not answer:
        raise RuntimeError("The model returned an empty answer")
    return answer


async def run(question, model):
    async def handle(message):
        print(f"Worker received {message['message_id']}. Loading {model.name}.", flush=True)
        return await asyncio.to_thread(infer, model, message["payload"])

    async with connect(ENDPOINT, "presenter") as sender:
        receipt = await call(sender, "send", recipient=ACTOR, payload=question,
                             reply_required=True, idempotency_key=uuid.uuid4().hex)
        mid = receipt["message_id"]
        print(f"Worker offline. Sent {mid}\nQuestion: {question}", flush=True)
        async with asyncio.timeout(30):
            while True:
                status = await call(sender, "status", message_id=mid)
                if status["state"] == "delivered":
                    break
                if status["state"] in ("read", "replied"):
                    raise RuntimeError("Another consumer is handling the demo actor")
                await asyncio.sleep(0.2)
        print("Zeus confirms delivery to the inbox. Starting the recipient worker now.", flush=True)
        worker = asyncio.create_task(dispatch(ENDPOINT, {ACTOR: handle}, JOURNAL, hub="zeus/mx_offline_demo"))
        try:
            async with asyncio.timeout(180):
                while True:
                    if worker.done():
                        await worker
                        raise RuntimeError("Worker stopped before completion")
                    status = await call(sender, "status", message_id=mid)
                    if status["state"] == "replied":
                        history = await call(sender, "history", conversation_id=receipt["conversation_id"])
                        replies = [m for m in history["messages"] if m["in_reply_to"] == mid]
                        original = next(m for m in history["messages"] if m["message_id"] == mid)
                        if len(replies) != 1:
                            raise RuntimeError(f"Expected one correlated reply, got {len(replies)}")
                        with closing(sqlite3.connect(JOURNAL)) as journal:
                            position = journal.execute("SELECT cursor FROM position WHERE actor=?", (ACTOR,)).fetchone()
                        if position and position[0] >= original["cursor"]:
                            print(f"Reply: {replies[0]['payload']}\nVerified one correlated reply and checkpoint {position[0]}.")
                            break
                    await asyncio.sleep(0.2)
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", default="What planet is known as the Red Planet, and why?")
    args = parser.parse_args()
    path = Path(os.environ.get("MX_DEMO_MODEL", MODEL))
    if not path.is_file():
        parser.error("Set MX_DEMO_MODEL to a local chat-capable GGUF model")
    with tunnel():
        asyncio.run(run(args.question, path))
