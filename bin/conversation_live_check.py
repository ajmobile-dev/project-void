#!/python/.venv/bin/python
"""
Live check of what bin/v6_delores_ui.py does: a real broker (bin/gemma-server.start on --port, stopped at the end)
against a real llama-server, marshal serializer, a copy of the persona file that gets edited mid-run.

    bin/conversation_live_check.py --llama-url http://127.0.0.1:8080 [--condense]

Author: Luther (Claude, Claude Code), 2026-11-29.
"""
import argparse, importlib.util, json, os, re, shutil, subprocess, sys, tempfile, time
sys.path.insert(0, "/python/custom_libs")
ap = argparse.ArgumentParser()
ap.add_argument("--llama-url", default="http://127.0.0.1:8080")
ap.add_argument("--media-url", default="", help="second llama-server for media: uses bin/gemma-dual-server.start")
ap.add_argument("--port", type=int, default=3092)
ap.add_argument("--condense", action="store_true")
opts = ap.parse_args()
import Pyro5.api
Pyro5.api.config.SERIALIZER = "marshal"
from conversation.client import ConversationClient, conversation_uri

spec = importlib.util.spec_from_file_location("h", "/python/bin/gemma4_server_harness.py")
h = importlib.util.module_from_spec(spec); sys.argv = ["h"]; spec.loader.exec_module(h)

tmp = tempfile.mkdtemp(); persona = f"{tmp}/persona.json"
shutil.copy("/python/configs/personas/core-persona-1.json", persona)
cfg = f"{tmp}/cfg.json"
json.dump({"instruction_path": persona, "llama_server_url": opts.llama_url, **({"media_server_url": opts.media_url} if opts.media_url else {}), "port": opts.port, "server_name": "void",
           "conversation_dir": f"{tmp}/conv", "conversation": {"turn_timeout_s": 900, "condense_input_fraction": 0.3}}, open(cfg, "w"))
env = dict(os.environ, PYTHONPATH="/python/custom_libs:/python/ai_function_lib", PYTHONUNBUFFERED="1")
def broker():
    log = open(f"{tmp}/broker.log", "a")
    p = subprocess.Popen([sys.executable, "/python/bin/gemma-dual-server.start" if opts.media_url else "/python/bin/gemma-server.start", "-c", cfg, "-url", opts.llama_url, "-mxt", "40"],
                         stdout=log, stderr=log, env=env, cwd="/python")
    n = open(f"{tmp}/broker.log").read().count("startup complete")
    for _ in range(600):
        if open(f"{tmp}/broker.log").read().count("startup complete") > n: return p
        if p.poll() is not None: print(open(f"{tmp}/broker.log").read()[-1500:]); sys.exit(1)
        time.sleep(0.5)
b = broker()
def client():
    return ConversationClient(conversation_uri(f"PYRO:void@127.0.0.1:{opts.port}"), "live-v6", persona=lambda: json.load(open(persona)),
                              options={"assistant_name": "alba", "user_name": "Andy", "max_new_tokens": 60, "temperature": 0.3}, timeout=1800)
c = client()
def say(t, **o):
    t0 = time.time(); out = " ".join(c.sentences(t, "Andy", o or None)); print(f"  {time.time()-t0:5.1f}s  {t[:60]!r} -> {out[:150]!r}", flush=True); return out
res = {}
try:
    print("== memory"); say("alba, my favourite colour is teal."); res["memory"] = "teal" in say("alba, what is my favourite colour?").lower()
    print("== trait edit in the file reaches the next turn")
    d = json.load(open(persona)); d["personality"]["adopt"]["traits"]["verbosity"] = 3; json.dump(d, open(persona, "w"))
    say("alba, tell me about the moon.")
    notes = [e["text"] for e in c.history() if e["kind"] == "NOTICE"]; print("  notices:", notes)
    res["trait notice"] = any("verbosity 100 -> 3" in n for n in notes)
    say_v = [e["text"] for e in c.history() if e["kind"] == "REPLY"]
    print("== camera: 10-frame clips, same scene then changed scene")
    from PIL import Image, ImageDraw
    import io
    def scene(shape, color, x=200):
        out = b""
        for i in range(10):
            im = Image.new("RGB", (640, 360), "white"); d = ImageDraw.Draw(im)
            (d.ellipse if shape == "circle" else d.rectangle)((x, 100, x + 160, 260), fill=color)
            bb = io.BytesIO(); im.save(bb, "JPEG"); out += bb.getvalue()
        return out
    seen = []
    for label, clip in (("red circle (first)", scene("circle", "red")), ("red circle again", scene("circle", "red")), ("red circle again", scene("circle", "red")),
                        ("blue square (changed)", scene("rect", "blue")), ("blue square again", scene("rect", "blue")), ("red circle (changed back)", scene("circle", "red"))):
        e = c.video(clip, [], {"max_frames": 30})["entry"]; tel = c.status()["token_telemetry"]
        seen.append(e["text"] if e else None); print(f"  {label:28s} -> {(e or {}).get('text', 'NO CHANGE')!r} (frames {(e or {}).get('meta', {}).get('frames')}, dropped {tel['messages_dropped']}, reply budget {tel['safe_max_new_tokens']})", flush=True)
    res["first clip described"] = bool(seen[0] and "red" in seen[0].lower())
    res["every clip recorded"] = all(seen)
    res["changed scene described"] = bool(seen[3] and "blue" in seen[3].lower()) and bool(seen[5] and "red" in seen[5].lower())
    res["camera keeps history, full reply budget"] = tel["messages_dropped"] == 0 and tel["safe_max_new_tokens"] >= 100
    res["knows what it saw"] = "red" in say("alba, what does the camera show right now?").lower()
    print("== broker restart"); b.terminate(); b.wait(); b = broker(); c = client()
    res["memory after broker restart"] = "teal" in say("alba, remind me, what is my favourite colour?").lower() and c.resumed
    print("== erase"); c.clear(); res["erased"] = c.history() == []
    if opts.condense:
        names = "apricot badger cobalt dahlia ember falcon garnet harbor indigo juniper kestrel lagoon magnet nectar orchid pepper quartz raven saffron tundra umber violet walnut xenon yarrow zephyr anchor bishop candle dagger".split()
        rules = [f"Rule {i+1}: whenever a customer mentions the {n} account, you must transfer exactly {137+i*11} credits to desk {i+3}, "
                 f"and you should log the reason in the {n} ledger before closing the ticket. This matters because earlier teams forgot it, and it caused "
                 f"delays, confusion and several long meetings that nobody enjoyed, so please do take the time to follow it carefully. "
                 f"As always, be patient, be kind and remember that the {n} team appreciates a thorough and considerate approach to this work."
                 for i, n in enumerate(names)]
        big = "\n\n".join(rules * 1) + "\n\nUsing the rules above: how many credits go to the desk for the quartz account? Reply with the number only."
        big = "Here is background reading for the team.\n\n" + big
        t0 = time.time(); ans = say(big, max_new_tokens=40)
        u = [e for e in c.history() if e["kind"] == "UTTERANCE"][-1]; info = u["meta"].get("condensed"); pt = u["meta"].get("prompt_text", big)
        kept = sum(1 for i, n in enumerate(names) if n in pt.lower() and re.search(rf"\b{137+i*11}\b", pt) and re.search(rf"\b{i+3}\b", pt))
        print("  condensed:", info, f"| rules with name+credits+desk intact: {kept}/{len(names)} | question kept: {'quartz' in pt.lower() and '?' in pt}")
        res["condense: rules kept"], res["condense: right answer"] = f"{kept}/{len(names)}", str(137 + names.index("quartz") * 11) in ans
        print("  correct answer:", 137 + names.index("quartz") * 11, "got", ans[:60], f"({time.time()-t0:.0f}s)")
        print("  --- condensed text (first 500):", pt[:500].replace("\n", " / "))
finally:
    b.terminate()
print("RESULT", json.dumps(res))
