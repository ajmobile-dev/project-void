#!/usr/bin/env python3
"""Call any Pegasus service method locally or over Pyro5 from the command line.

    python -m pegasus.launcher.call time now
    python -m pegasus.launcher.call aws status '{"name_or_id": "ubuntu-0"}'
    python -m pegasus.launcher.call aws start '{"name_or_id": "ubuntu-0", "confirm": true}'
    python -m pegasus.launcher.call --remote 127.0.0.1:5440 weather current '{"place": "Queens, NY"}'

Replaces the one-off bin scripts (ec2.power-on, ec2.status, download-youtube.audio, ...)
with one entry point. Arguments are a JSON object of keyword arguments.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pegasus.launcher.serve import SERVICES, load_class  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("service", choices=sorted(SERVICES))
    parser.add_argument("method")
    parser.add_argument("kwargs", nargs="?", default="{}", help="JSON object of keyword arguments")
    parser.add_argument("--remote", help="host:port of a running launcher (default: run in-process)")
    args = parser.parse_args(argv)
    kwargs = json.loads(args.kwargs)
    if not isinstance(kwargs, dict):
        parser.error("kwargs must be a JSON object")
    cls = load_class(SERVICES[args.service])
    if args.remote:
        import Pyro5.api

        with Pyro5.api.Proxy(f"PYRO:{cls.object_id}@{args.remote}") as proxy:
            result = getattr(proxy, args.method)(**kwargs)
    else:
        from pegasus.common.pyro_service import service_methods

        if args.method not in service_methods(cls):
            parser.error(f"{args.service} has no service method {args.method!r}; "
                         f"choose from {', '.join(sorted(service_methods(cls)))}")
        result = getattr(cls(), args.method)(**kwargs)
    json.dump(result, sys.stdout, indent=2, default=str)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
