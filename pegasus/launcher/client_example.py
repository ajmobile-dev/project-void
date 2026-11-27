#!/usr/bin/env python3
"""Minimal client: connect to a running launcher and call a few services.

    python -m launcher.serve --services files,system,token_counter,sql_batch &
    python -m launcher.client_example --port 5440

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import argparse
import json

import Pyro5.api


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5440)
    args = parser.parse_args()

    def proxy(object_id: str):
        return Pyro5.api.Proxy(f"PYRO:{object_id}@{args.host}:{args.port}")

    with proxy("pegasus.system") as system:
        print(json.dumps(system.health(), indent=2))
        print(json.dumps(system.memory(), indent=2))
    with proxy("pegasus.sql_batch") as sql:
        print(json.dumps(sql.preview("staging.text_ext", "staging.text", 1_250_000, 500_000), indent=2))
    with proxy("pegasus.token_counter") as counter:
        print(json.dumps(counter.describe(), indent=2))


if __name__ == "__main__":
    main()
