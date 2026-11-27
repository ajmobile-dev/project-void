#!/usr/bin/env python3
"""Start Pegasus services over Pyro5, in one of two modes.

Multiplexed (default; Beck's broker mode): one daemon serves any set of
services on one port.

    python -m pegasus.launcher.serve                                  # all services, 127.0.0.1:5440
    python -m pegasus.launcher.serve --services datasets,token_counter --port 5441
    python -m pegasus.launcher.serve --node broker                    # the manifest's services for a node
    python -m pegasus.launcher.serve --legacy-ids                     # plus old object ids

Cluster (Gideon's per-service mode): one daemon per service on the port from
``pegasus/cluster_manifest.json``, optionally registered in a Pyro5 name
server and advertised through a NAT address.

    python -m pegasus.launcher.serve --cluster --service spot_finetune
    python -m pegasus.launcher.serve --cluster --service pretraining --host 10.0.0.5 --nathost 172.31.2.221 --ns

Every service is registered under ``pegasus.<name>``, for example
``PYRO:pegasus.datasets@127.0.0.1:5440``. With ``--legacy-ids`` the services
that replace older Pyro5 servers also answer to those ids (``dataset_server``,
``dataset-server``, ``standalone-tokenizer``).

Pyro5 has no authentication. Both modes bind to 127.0.0.1 unless told
otherwise; any other address prints a warning, and the ports must stay closed
to the internet.

Authors: Beck (Claude, Claude Code), 2026-11-26 (multiplexed launcher);
Luther (Claude, Claude Code), 2026-11-27 (cluster mode, name server, NAT,
node selection; merged from Gideon's service_launcher.py).
"""

from __future__ import annotations

import argparse
import importlib
import logging
import pathlib
import signal
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pegasus.common.config import env, env_int, load_cluster_env, node_name  # noqa: E402
from pegasus.common.manifest import service_entry, services_for_node  # noqa: E402

log = logging.getLogger("pegasus.serve")
LOOPBACK = ("127.0.0.1", "localhost", "::1")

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
    "spot_finetune": "pegasus.model_setup_and_init.spot_finetune:SpotFineTuneService",
    "pipeline": "pegasus.model_setup_and_init.pipeline:PipelineService",
    # LLM database
    "rag": "pegasus.llm_database_stuff.rag_service:RagService",
    "documents": "pegasus.llm_database_stuff.documents:DocumentService",
    "postgres": "pegasus.llm_database_stuff.postgres:PostgresService",
    "sql_batch": "pegasus.llm_database_stuff.sql_batch:SqlBatchService",
    # LLM tooling
    "tools": "pegasus.tooling.router:ToolRouterService",
}


def load_class(spec: str):
    module, cls = spec.split(":")
    return getattr(importlib.import_module(module), cls)


def warn_if_exposed(host: str, port: int) -> None:
    if host not in LOOPBACK:
        banner = "!" * 78
        log.warning("%s\nPyro5 has NO authentication. %s:%s accepts calls from anyone who can reach it.\n"
                    "Bind to 127.0.0.1, or keep this port on a private, firewalled network.\n%s",
                    banner, host, port, banner)


def build_daemon(names: list[str], host: str, port: int, legacy_ids: bool = False, nathost: str | None = None):
    """One daemon with every named service registered under its object id(s)."""
    import Pyro5.api

    kwargs = {"host": host, "port": port}
    if nathost:
        kwargs.update(nathost=nathost, natport=0)
    daemon = Pyro5.api.Daemon(**kwargs)
    uris = {}
    for name in names:
        cls = load_class(SERVICES[name])
        instance = cls()
        uris[cls.object_id] = str(daemon.register(instance, objectId=cls.object_id))
        # aliases share the instance, so stateful services (mounted datasets, loaded adapters) look the same
        for object_id in (cls.legacy_object_ids if legacy_ids else ()):
            uris[object_id] = str(daemon.register(instance, objectId=object_id, force=True))
    return daemon, uris


def register_with_ns(uris: dict, ns_host: str, ns_port: int) -> list[str]:
    import Pyro5.core

    ns = Pyro5.core.locate_ns(host="127.0.0.1" if ns_host in ("", "0.0.0.0") else ns_host, port=ns_port)
    names = []
    for object_id, uri in uris.items():
        ns.register(object_id, uri, metadata={f"node:{node_name()}"})
        names.append(object_id)
    return names


def _serve(daemon, ns_names: list[str], ns_host: str, ns_port: int) -> None:
    def stop(signum, _frame):
        # Calling daemon.shutdown() here would wait (5 s) for the request loop this handler interrupted;
        # unwinding the loop and closing in the finally block below exits at once.
        log.info("signal %s: shutting down", signum)
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        daemon.requestLoop()
    except KeyboardInterrupt:
        pass
    finally:
        if ns_names:
            try:
                import Pyro5.core

                ns = Pyro5.core.locate_ns(host=ns_host if ns_host not in ("", "0.0.0.0") else "127.0.0.1",
                                          port=ns_port)
                for name in ns_names:
                    ns.remove(name)
            except Exception as exc:  # name server gone: nothing to clean up
                log.info("name server cleanup skipped: %s", exc)
        daemon.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--services", default="all", help="comma-separated names, or 'all': " + ", ".join(SERVICES))
    parser.add_argument("--node", help="serve the services the manifest assigns to this node (broker, void-0, ...)")
    parser.add_argument("--host", default=env("PYRO_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=None, help="default 5440, or the manifest port with --cluster")
    parser.add_argument("--cluster", action="store_true", help="per-service mode: one service on its manifest port")
    parser.add_argument("--service", help="the service to run with --cluster")
    parser.add_argument("--nathost", default=env("PYRO_NATHOST", ""), help="address to advertise behind NAT")
    parser.add_argument("--ns", action="store_true", help="register in a Pyro5 name server")
    parser.add_argument("--ns-host", default=env("PYRO_NS_HOST", "127.0.0.1"))
    parser.add_argument("--ns-port", type=int, default=env_int("PYRO_NS_PORT", 9090))
    parser.add_argument("--cluster-env", action="store_true",
                        help="load /etc/void/cluster.env (or $PEGASUS_CLUSTER_ENV) first; "
                             "never overrides set variables")
    parser.add_argument("--legacy-ids", action="store_true", help="also register the old object ids")
    parser.add_argument("--list", action="store_true", help="print the services, ports and tiers, then exit")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.cluster_env:
        added = load_cluster_env()
        log.info("cluster env: %d variable(s) added", len(added))

    if args.list:
        print(f"{'NAME':14s} {'PORT':5s} {'TIER':7s} {'NODES':32s} CLASS")
        for name, spec in SERVICES.items():
            entry = service_entry(name)
            tier = load_class(spec).tier
            print(f"{name:14s} {entry['port']:<5d} {tier:7s} {','.join(entry['nodes']):32s} {spec}")
        return 0

    if args.cluster:
        if not args.service or args.service not in SERVICES:
            parser.error(f"--cluster needs --service, one of: {', '.join(SERVICES)}")
        names = [args.service]
        port = args.port if args.port is not None else service_entry(args.service)["port"]
    else:
        if args.node:
            names = [n for n in services_for_node(args.node) if n in SERVICES]
            if not names:
                parser.error(f"the manifest assigns no services to node {args.node!r}")
        elif args.services == "all":
            names = list(SERVICES)
        else:
            names = [s.strip() for s in args.services.split(",") if s.strip()]
        port = args.port if args.port is not None else env_int("PYRO_PORT", 5440)
    unknown = [n for n in names if n not in SERVICES]
    if unknown:
        parser.error(f"unknown services: {unknown}")

    warn_if_exposed(args.host, port)
    daemon, uris = build_daemon(names, args.host, port, args.legacy_ids, args.nathost or None)
    ns_names = register_with_ns(uris, args.ns_host, args.ns_port) if args.ns else []
    for uri in uris.values():
        print(uri, flush=True)
    _serve(daemon, ns_names, args.ns_host, args.ns_port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
