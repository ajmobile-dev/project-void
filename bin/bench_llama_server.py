#!/usr/bin/env python3
"""
Benchmark a running llama-server with the startup questions.

Sends each line of configs/init.questions.lst (or --questions FILE) as its own
chat request and prints llama-server's timings for each: prompt tokens and
speed, generated tokens and speed, and wall time. Ends with averages.

Uses only the standard library, so it runs in any Python 3.

Example:
    bench_llama_server.py --url http://127.0.0.1:8080 --max-tokens 128 --limit 5
"""

import argparse
import json
import time
import urllib.request
from pathlib import Path

DEFAULT_QUESTIONS = Path(__file__).resolve().parent.parent / "configs" / "init.questions.lst"


def ask(url: str, question: str, max_tokens: int, system: str | None, timeout: float) -> tuple[dict, str, float]:
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": question}]
    body = json.dumps({"messages": messages, "max_tokens": max_tokens, "cache_prompt": True}).encode()
    req = urllib.request.Request(f"{url.rstrip('/')}/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    start = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    wall = time.perf_counter() - start
    text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    return data.get("timings") or {}, text, wall


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    ap.add_argument("--max-tokens", type=int, default=128)
    ap.add_argument("--limit", type=int, default=0, help="Only the first N questions (0 = all)")
    ap.add_argument("--system", type=Path, help="Optional system prompt file, to measure a Delores-sized prompt")
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--show", action="store_true", help="Print each answer")
    args = ap.parse_args()

    questions = [q.strip() for q in args.questions.read_text().splitlines() if q.strip()]
    if args.limit:
        questions = questions[: args.limit]
    system = args.system.read_text() if args.system else None

    print(f"{'#':>2}  {'prompt tok':>10} {'prompt t/s':>10}  {'gen tok':>7} {'gen t/s':>7}  {'wall s':>7}  question")
    rows = []
    for i, q in enumerate(questions, 1):
        t, text, wall = ask(args.url, q, args.max_tokens, system, args.timeout)
        row = (t.get("prompt_n", 0), t.get("prompt_per_second", 0.0),
               t.get("predicted_n", 0), t.get("predicted_per_second", 0.0), wall)
        rows.append(row)
        print(f"{i:>2}  {row[0]:>10} {row[1]:>10.1f}  {row[2]:>7} {row[3]:>7.1f}  {row[4]:>7.1f}  {q[:50]}", flush=True)
        if args.show:
            print("    " + text.strip().replace("\n", "\n    ") + "\n")

    if rows:
        n = len(rows)
        gen_tok = sum(r[2] for r in rows)
        gen_time = sum(r[2] / r[3] for r in rows if r[3])
        print(f"\n{n} questions, {sum(r[4] for r in rows):.1f} s total wall time")
        print(f"average prompt speed: {sum(r[1] for r in rows) / n:.1f} t/s"
              f"  |  overall generation speed: {gen_tok / gen_time if gen_time else 0:.1f} t/s")


if __name__ == "__main__":
    main()
