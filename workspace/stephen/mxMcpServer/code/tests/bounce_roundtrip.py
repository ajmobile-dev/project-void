"""Bounce notices acceptance test (docs/gideon-desk-only-regression.md, "Bounce notices").

    MQ_BOUNCE_URL=http://127.0.0.1:18766/mcp   the hub under test (default: live hub through the mobile tunnel)

Safe on the live hub: it registers two throwaway names (bt-alice-xxxx, bt-bob-xxxx) and releases them on exit."""
import asyncio, json, os, time, uuid
import selfreg_roundtrip as t
t.URL = os.environ.get("MQ_BOUNCE_URL", "http://127.0.0.1:18766/mcp")

def key(): return str(uuid.uuid4())

async def inbox(s, want, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        page = (await s.call_tool("receive", {"cursor": 0})).structured_content
        hits = [m for m in page.get("messages", []) if want(m)]
        if hits: return hits[0]
        await asyncio.sleep(0.2)
    return None

async def main():
    a, b = "bt-alice-" + uuid.uuid4().hex[:4], "bt-bob-" + uuid.uuid4().hex[:4]
    ok = True
    async with t.connect(a) as alice:
        # 1. send to a name that is not connected: instant refusal
        t0 = time.monotonic()
        r = await alice.call_tool("send", {"recipient": "bt-ghost", "payload": {"text": "hi"}, "idempotency_key": key()})
        print("1 offline send:", r.is_error, t.text(r), f"{(time.monotonic()-t0)*1000:.0f} ms")
        ok &= bool(r.is_error)
        async with t.connect(b) as bob:
            ask = (await alice.call_tool("send", {"recipient": b, "payload": {"text": "answer me"}, "reply_required": True, "idempotency_key": key()})).structured_content
            plain = (await alice.call_tool("send", {"recipient": b, "payload": {"text": "fyi"}, "idempotency_key": key()})).structured_content
            answered = (await alice.call_tool("send", {"recipient": b, "payload": {"text": "ping"}, "reply_required": True, "idempotency_key": key()})).structured_content
            got = await inbox(bob, lambda m: m.get("message_id") == answered["message_id"] or m.get("id") == answered["message_id"])
            print("  bob got ping:", bool(got))
            await bob.call_tool("reply", {"in_reply_to": answered["message_id"], "payload": {"text": "pong"}, "idempotency_key": key()})
            await asyncio.sleep(1)
        t0 = time.monotonic()  # bob's DELETE has been sent
        bounce = await inbox(alice, lambda m: m.get("sender") == "#hub")
        print("2 bounce:", f"{(time.monotonic()-t0)*1000:.0f} ms after bob left" if bounce else "NONE")
        if bounce: print("  ", json.dumps(bounce)[:400])
        await asyncio.sleep(1)
        page = (await alice.call_tool("receive", {"cursor": 0})).structured_content
        hub = [m for m in page["messages"] if m.get("sender") == "#hub"]
        print("  #hub notices:", len(hub), "(want 1: only the unanswered reply_required)")
        ok &= bounce is not None and len(hub) == 1
        for name, m in (("ask", ask), ("plain", plain), ("answered", answered)):
            st = (await alice.call_tool("status", {"message_id": m["message_id"]})).structured_content
            print(f"3 status {name}: {st['state']}")
        ok &= (await alice.call_tool("status", {"message_id": ask["message_id"]})).structured_content["state"] == "bounced"
        ok &= (await alice.call_tool("status", {"message_id": answered["message_id"]})).structured_content["state"] == "replied"
    print("PASS" if ok else "FAIL")
    raise SystemExit(0 if ok else 1)

asyncio.run(main())
