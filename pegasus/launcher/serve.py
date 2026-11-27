#!/usr/bin/env python3
"""Start a Pyro5 daemon that serves Beck Gold Standard services.

    python -m launcher.serve                         # all services, 127.0.0.1:5440
    python -m launcher.serve --services datasets,token_counter --port 5441
    python -m launcher.serve --host 0.0.0.0 --legacy-ids   # LAN, plus old object ids

Each service is registered under its object id, for example
``PYRO:beck.datasets@127.0.0.1:5440``. With ``--legacy-ids`` the services
that replace older Pyro5 servers are also registered under those servers'
ids (``dataset_server``, ``dataset-server``, ``standalone-tokenizer``) so old
clients only need the new port.

Pyro5 has no authentication. The default bind address is 127.0.0.1; binding
to another address prints a warning, and the ports must stay closed to the
internet (the same rule as the Void broker on 3080 to 3082).

Port choice: 5440 by default (``BECK_PYRO_PORT``; ``PEGASUS_PYRO_PORT`` also works). The old scripts used 5433
(tokenizer), 5434 and 6433 (datasets); Void uses 3080 to 3082 and 9090.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import argparse
import importlib
import logging
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: short name -> "module:Class"
SERVICES = {
    # Pegasus services (utilities)
    "time": "pegasus.utilities.time_calendar:TimeService",
    "weather": "pegasus.utilities.weather:WeatherService",
    "news": "pegasus.utilities.news:NewsService",
    "routes": "pegasus.utilities.routes:RoutesService",
    "files": "pegasus.utilities.file_utils:FileUtils",
    "system": "pegasus.utilities.system_utils:SystemUtils",
    "network": "pegasus.utilities.network:NetworkService",
    "media": "pegasus.utilities.media:MediaService",
    "speech_out": "pegasus.utilities.speech_out:SpeechOutService",
    "speech_in": "pegasus.utilities.speech_in:SpeechInService",
    "speaker_id": "pegasus.utilities.speaker_id:SpeakerIdService",
    "smart_home": "pegasus.utilities.smart_home:SmartHomeService",
    "aws": "pegasus.utilities.aws_ops:AwsService",
    "cameras": "pegasus.utilities.cameras:CameraService",
    "faces": "pegasus.utilities.faces:FaceService",
    "image_gen": "pegasus.utilities.image_gen:ImageGenService",
    "video": "pegasus.utilities.video_utils:VideoUtils",
    "model_ops": "pegasus.utilities.model_ops:ModelOpsService",
    "web": "pegasus.utilities.web_utils:WebUtils",
    "shell": "pegasus.utilities.shell:ShellService",
    "inference": "pegasus.utilities.inference_service:InferenceService",
    # model setup and initialisation
    "token_counter": "pegasus.model_setup_and_init.token_counter:TokenCounterService",
    "tokenizer": "pegasus.model_setup_and_init.tokenizer_service:TokenizerService",
    "datasets": "pegasus.model_setup_and_init.dataset_service:DatasetService",
    "model_factory": "pegasus.model_setup_and_init.model_factory:ModelFactory",
    "pretraining": "pegasus.model_setup_and_init.pretraining:PretrainingService",
    "fine_tuning": "pegasus.model_setup_and_init.fine_tuning:FineTuningService",
    # LLM database
    "rag": "pegasus.llm_database_stuff.rag_service:RagService",
    "documents": "pegasus.llm_database_stuff.documents:DocumentService",
    "postgres": "pegasus.llm_database_stuff.postgres:PostgresService",
    "sql_batch": "pegasus.llm_database_stuff.sql_batch:SqlBatchService",
}


def load_class(spec: str):
    module, cls = spec.split(":")
    return getattr(importlib.import_module(module), cls)


def build_daemon(names: list[str], host: str, port: int, legacy_ids: bool = False):
    import Pyro5.api

    daemon = Pyro5.api.Daemon(host=host, port=port)
    uris = {}
    for name in names:
        cls = load_class(SERVICES[name])
        ids = [cls.object_id] + (list(cls.legacy_object_ids) if legacy_ids else [])
        for object_id in ids:
            uris[object_id] = str(daemon.register(cls(), objectId=object_id))
    return daemon, uris


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--services", default="all", help="comma-separated names, or 'all': " + ", ".join(SERVICES))
    parser.add_argument("--host", default=os.environ.get("BECK_PYRO_HOST", "127.0.0.1"))
    default_port = os.environ.get("PEGASUS_PYRO_PORT") or os.environ.get("BECK_PYRO_PORT", "5440")
    parser.add_argument("--port", type=int, default=int(default_port))
    parser.add_argument("--legacy-ids", action="store_true", help="also register the old object ids")
    parser.add_argument("--list", action="store_true", help="print the services and exit")
    args = parser.parse_args(argv)

    if args.list:
        for name, spec in SERVICES.items():
            print(f"{name:14s} {spec}")
        return 0
    names = list(SERVICES) if args.services == "all" else [s.strip() for s in args.services.split(",") if s.strip()]
    unknown = [n for n in names if n not in SERVICES]
    if unknown:
        parser.error(f"unknown services: {unknown}")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        logging.warning("Pyro5 has no authentication: %s:%s must not be reachable from the internet",
                        args.host, args.port)
    daemon, uris = build_daemon(names, args.host, args.port, args.legacy_ids)
    for uri in uris.values():
        print(uri, flush=True)
    try:
        daemon.requestLoop()
    except KeyboardInterrupt:
        pass
    finally:
        daemon.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
