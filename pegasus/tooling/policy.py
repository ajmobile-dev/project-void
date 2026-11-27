"""Risk policy for tools: "read", "write" or "destructive".

A method's own ``@service_method(risk=...)`` wins. For the many methods that
predate the merge, this table and the name rules below decide. Anything not
recognised is treated as "write", never as harmless.

* read: no side effects outside the call (queries, estimates, generation).
* write: creates or changes files, indexes, adapters, models or jobs.
* destructive: deletes data, spends money, runs commands, writes to a
  database, or controls physical devices. Routers refuse these unless the
  caller passes confirm=true, and exports leave them out unless asked.

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

OVERRIDES: dict[str, str] = {
    # deleting or overwriting data
    "files.remove": "destructive",
    "rag.clear": "destructive",
    "datasets.remove_columns": "write", "media.remove_silences": "write",
    # money and remote machines
    "aws.start": "destructive", "aws.stop": "destructive", "aws.change_type": "destructive",
    "aws.launch_spot": "destructive", "aws.import_image": "destructive",
    # commands and databases
    "shell.run": "destructive",
    "postgres.execute": "destructive", "postgres.insert_rows": "destructive", "postgres.call_function": "destructive",
    # physical devices in the house
    "smart_home.harmony_command": "destructive", "smart_home.harmony_activity": "destructive",
    "smart_home.apple_tv": "destructive",
    "speech_in.set_volume": "write", "speech_in.set_mute": "write",
    # privacy-sensitive capture and identity data
    "cameras.snapshot": "write", "cameras.record": "write", "faces.enroll": "write", "speaker_id.enroll": "write",
    "speech_out.clone_voice": "write",
    # read-only despite their names
    "network.check_ports": "read", "routes.drive": "read", "inference.generate": "read", "inference.chat": "read",
    "inference.answer_with_context": "read", "inference.describe_image": "read", "image_gen.generate": "write",
    "spot_finetune.generate": "read", "spot_finetune.compare": "read", "speech_in.listen": "read",
    "speech_in.transcribe": "read", "speech_out.synthesize": "read", "tokenizer.tokenize": "read",
    "tokenizer.decode": "read", "documents.extract": "read", "model_factory.smoke_generate": "read",
    "speech_in.route": "read", "speech_in.correct_name": "read", "files.tsv_to_records": "read",
    # write despite read-looking names
    "datasets.tokenize_saved": "write", "media.convert_image": "write",
}

READ_PREFIXES = ("get_", "list_", "count", "describe", "health", "status", "search", "query", "probe", "inspect",
                 "stats", "head", "summary", "plan", "catalog", "sample", "find_", "preview", "estimate", "recommend",
                 "now", "convert", "current", "forecast", "geocode", "top_", "headlines", "topics", "local",
                 "resolve", "public_ip", "banner", "voices", "speakers", "known_people", "identify", "compare",
                 "column_names", "text_column_types", "read_", "line_count", "address_space_limit", "cpu", "gpus",
                 "memory", "metrics", "preflight", "cluster_layout", "job_status", "llm_timestamp", "all_topics",
                 "wins_local", "video_info", "instances", "month_to_date_cost", "network_ids", "spot_availability",
                 "nyc_traffic", "harmony_devices", "harmony_config", "apple_tv_devices", "allowed", "is_action",
                 "tables", "google_models", "probe_google_key", "schema_sql", "fetch_", "list", "size_grid",
                 "routes", "tokenize", "decode", "report", "get_batch", "mount", "unmount", "sniff", "chars")
DESTRUCTIVE_WORDS = ("remove", "delete", "drop", "purge", "wipe", "clear", "terminate", "shutdown", "kill")


def classify(service: str, method: str, declared: str | None = None) -> str:
    if declared:
        return declared
    key = f"{service}.{method}"
    if key in OVERRIDES:
        return OVERRIDES[key]
    if any(w in method for w in DESTRUCTIVE_WORDS):
        return "destructive"
    if method.startswith(READ_PREFIXES):
        return "read"
    return "write"


#: methods that talk to systems outside this host (the MCP openWorldHint)
OPEN_WORLD_SERVICES = {"weather", "news", "routes", "web", "aws", "network", "media", "model_ops", "smart_home"}


def open_world(service: str, method: str, declared: bool | None = None) -> bool:
    if declared is not None:
        return declared
    return service in OPEN_WORLD_SERVICES or method in ("download", "download_parquet", "list_parquet_urls",
                                                        "ingest_url", "stage_oem_tokenizer")
