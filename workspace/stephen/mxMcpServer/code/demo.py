"""Send a reply-required question to the running local dispatcher."""
import asyncio
import os
import uuid

from dispatcher import call, connect


async def main():
    endpoint = os.environ.get("MQ_HUB_URL", "http://127.0.0.1:8765/mcp").removesuffix("/mcp")
    async with connect(endpoint, "claude") as claude:
        receipt = await call(claude, "send", recipient="stephen", payload="Are you awake?",
                             reply_required=True, idempotency_key=str(uuid.uuid4()))
        print("Request", receipt, flush=True)
        for _ in range(60):
            page = await call(claude, "receive", conversation_id=receipt["conversation_id"])
            for message in page["messages"]:
                if message["in_reply_to"] == receipt["message_id"]:
                    print("Reply", message["payload"])
                    return
            await asyncio.sleep(0.5)
        print("Still awaiting a reply. The request remains in the conversation.")


if __name__ == "__main__":
    asyncio.run(main())
