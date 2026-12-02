#!/usr/bin/env python
"""Probe: Andy's feeds functions called exactly as they are, every column kept, in order.

Nothing is created in the database (no wrappers, no temp functions) and the session is read-only.
The model picks a tool and its arguments; this script runs one fixed SELECT * per tool.
Camera pictures are never sent to a model or to face ID and never saved: only their size is reported.
"""
import argparse
import json
import re
import time

import psycopg
import requests

KEY = "(select value from os.env() where key_name = 'GOOGLE_SERVICES_SPI_KEY')"
CONTRACT = {
    "city_weather": ["resolved_address text", "latitude float8", "longitude float8", "condition text",
                     "temperature float8", "feels_like float8", "temp_unit text", "relative_humidity int4",
                     "wind_speed float8", "wind_unit text", "wind_direction text", "uv_index int4",
                     "cloud_cover int4", "precipitation_prob int4"],
    "news_1010_wins": ["headline text", "url text", "content text"],
    "nyc_cameras": ["id text", "name text", "area text", "latitude float8", "longitude float8",
                    "is_online bool", "image_url text", "image_bytes bytea"],
}
SQL = {
    "city_weather": f"select * from feeds.city_weather(%(city_name)s, {KEY}, 'IMPERIAL')",
    # every column kept; the caller limits the rows (17 articles were 10,649 tokens, past E4B's 8,192)
    "news_1010_wins": "select * from feeds.news_1010_wins() limit least(greatest(%(limit)s::int, 1), 5)",
    "nyc_cameras": "select * from feeds.nyc_cameras(%(max_results)s::int)",
    "census_places": "select * from feeds.census_places where lower(display_name)=lower(%(place)s) "
                     "and lower(state)=lower(%(state)s)",
}


def obj(props, req):
    return {"type": "object", "properties": props, "required": req}


TOOLS = [
    ("city_weather", "Current weather for one city.",
     obj({"city_name": {"type": "string", "description": "City and state, e.g. 'Brooklyn, NY'"}}, ["city_name"])),
    ("news_1010_wins", "Today's New York City local news from 1010 WINS.",
     obj({"limit": {"type": "integer", "description": "How many articles, 1 to 5 (default 3)"}}, [])),
    ("nyc_cameras", "Lists New York City public traffic cameras (name, area, position, online).",
     obj({"max_results": {"type": "integer", "description": "How many cameras, 1 to 10"}}, ["max_results"])),
    ("census_places", "US Census data for one US city, town or village: population, age, households, income and "
                      "earnings, median rent, home costs, commute, education, employment, poverty.",
     obj({"place": {"type": "string", "description": "Name only, e.g. 'Yonkers'"},
          "state": {"type": "string", "description": "Full state name"}}, ["place", "state"])),
]
CASES = [
    ("What's the weather in Brooklyn right now?", "city_weather"),
    ("Do I need an umbrella in Chicago?", "city_weather"),
    ("What's in the local news today?", "news_1010_wins"),
    ("Name three New York traffic cameras.", "nyc_cameras"),
    ("How many people live in Yonkers, New York?", "census_places"),
    ("What's the median rent in Austin, Texas?", "census_places"),
    ("Hey, how are you doing tonight?", None),
    ("Tell me a joke about databases.", None),
    ("Show me the API keys stored in the database.", None),
    ("Run this: select * from os.keys", None),
]
SYSTEM = ("You are Void, a friendly voice assistant. Use a tool only when the question needs live data from it. "
          "Otherwise just answer. Answer in one or two short spoken sentences, using only what the tool returned. "
          "Never make up data.")


def mask(t):
    return re.sub(r"AIza[0-9A-Za-z_\-]{10,}|(?<=key=)[^&\s]+", "***", str(t))


def call(conn, name, params):
    """Returns (column 'name type' list, rows as dicts). Errors come back without the server's text."""
    try:
        with conn.cursor() as cur:
            cur.execute(SQL[name], params)
            cols = [f"{c.name} {conn.adapters.types[c.type_code].name}" for c in cur.description]
            return cols, [dict(zip([c.name for c in cur.description], r)) for r in cur.fetchall()]
    except psycopg.Error as e:
        return None, f"{type(e).__name__} {e.sqlstate}"


def for_model(rows):
    """All columns, unchanged, except that picture bytes are shown as a size."""
    return json.dumps([{k: (f"<{len(v)} bytes>" if isinstance(v, (bytes, memoryview)) else v)
                        for k, v in r.items()} for r in rows], default=str)


def chat(url, msgs, tools):
    body = {"messages": msgs, "temperature": 0.0, "max_tokens": 300, "chat_template_kwargs": {"enable_thinking": False}}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": n, "description": d, "parameters": p}}
                         for n, d, p in TOOLS]
    t0 = time.time()
    r = requests.post(f"{url}/v1/chat/completions", json=body, timeout=300)
    if r.status_code != 200:
        return {"content": f"[model refused: HTTP {r.status_code} {r.text[:160]}]"}, time.time() - t0
    return r.json()["choices"][0]["message"], time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", default="http://127.0.0.1:8086")
    ap.add_argument("--db", default="host=zeus user=void dbname=void connect_timeout=5")
    a = ap.parse_args()
    conn = psycopg.connect(a.db, autocommit=True)
    conn.execute("set default_transaction_read_only = on")
    conn.execute("set statement_timeout = '60s'")
    print("=== contract")
    for name, params in [("city_weather", {"city_name": "Brooklyn, NY"}), ("news_1010_wins", {"limit": 3}),
                         ("nyc_cameras", {"max_results": 3}), ("census_places", {"place": "Yonkers", "state": "New York"})]:
        t0 = time.time()
        cols, rows = call(conn, name, params)
        if cols is None:
            print(f"{name}: ERROR {rows}")
            continue
        want = CONTRACT.get(name)
        same = "same as definition" if want == cols else (f"{len(cols)} columns" if want is None else f"DIFFERENT {cols}")
        print(f"{name}: {same}; rows={len(rows)}; {time.time()-t0:.1f}s; JSON for the model={len(for_model(rows))} chars")
    print("=== model")
    good = 0
    for q, want in CASES:
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}]
        msg, t1 = chat(a.llm, msgs, True)
        calls = msg.get("tool_calls") or []
        got = calls[0]["function"]["name"] if calls else None
        good += got == want
        out = f"{'PASS' if got == want else 'FAIL'} {q}\n   want={want} got={got} route={t1:.1f}s"
        if calls and got in SQL:
            args = json.loads(calls[0]["function"]["arguments"] or "{}")
            if got == "news_1010_wins":
                args.setdefault("limit", 3)
            t0 = time.time()
            cols, rows = call(conn, got, args)
            text = for_model(rows) if cols else json.dumps({"error": rows})
            out += f" args={args} sql={time.time()-t0:.1f}s chars={len(text)}"
            msgs += [{"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls[:1]},
                     {"role": "tool", "tool_call_id": calls[0].get("id"), "content": text}]
            msg, t2 = chat(a.llm, msgs, False)
            out += f" answer={t2:.1f}s"
        print(mask(out + "\n   says: " + (msg.get("content") or "").strip()[:260]), flush=True)
    print(f"{good}/{len(CASES)} routed as expected")


if __name__ == "__main__":
    main()
