"""ShellService: run approved, read-only system commands, and spot action commands.

Pegasus service 17 (Shell commands). Pegasus marked this "New: design the
command allowlist first". This is that design, kept deliberately narrow:

* Only commands named in an allowlist run. Each entry is a fixed argument
  list; callers cannot add arguments, pipes or shell syntax, and nothing runs
  through a shell.
* The default allowlist is read-only status commands. Hosts can replace it
  with a JSON file at PEGASUS_SHELL_ALLOWLIST ({"name": ["argv", ...]}),
  which is where any state-changing command would have to be added on purpose.
* is_action_command implements the first step of the
  documents/action-command.instructions design: does an utterance start with
  one of the action phrases in documents/action-commands.list? Telling
  os-execute-command from llm-action-command still needs the LLM classifier
  prompt in that file.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess

from pegasus.common import BeckService, expose, service_method

DEFAULT_ALLOWLIST = {
    "uptime": ["uptime"],
    "disk_usage": ["df", "-h", "-x", "tmpfs", "-x", "devtmpfs"],
    "memory": ["free", "-h"],
    "gpu": ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
            "--format=csv"],
    "block_devices": ["lsblk", "-o", "NAME,SIZE,TYPE,MOUNTPOINTS"],
    "ip_addresses": ["ip", "-brief", "address"],
    "hostname": ["hostname"],
    "date": ["date"],
    "temperatures": ["sensors"],
    "failed_services": ["systemctl", "--failed", "--no-pager", "--plain"],
}
REPO_DOCS = pathlib.Path(__file__).resolve().parents[2] / "documents"


def documents_dir() -> pathlib.Path:
    """The documents directory: $DELORES_DOCUMENTS_DIR (as custom_libs/delores_paths.py uses), else
    /python/documents, else <repo>/documents (ai-development kept the files in the repo; ai-python does not)."""
    env = os.environ.get("DELORES_DOCUMENTS_DIR")
    for candidate in ([pathlib.Path(env)] if env else []) + [pathlib.Path("/python/documents"), REPO_DOCS]:
        if candidate.is_dir():
            return candidate
    return pathlib.Path(env) if env else REPO_DOCS


def load_allowlist() -> dict[str, list[str]]:
    path = os.environ.get("PEGASUS_SHELL_ALLOWLIST")
    if not path:
        return dict(DEFAULT_ALLOWLIST)
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not all(isinstance(v, list) and v and all(isinstance(a, str) for a in v) for v in data.values()):
        raise ValueError("[bad_allowlist] values must be non-empty lists of strings")
    return data


def action_phrases() -> list[str]:
    path = documents_dir() / "action-commands.list"
    if not path.exists():
        return []
    return [line.strip().lower() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@expose
class ShellService(BeckService):
    object_id = "pegasus.shell"

    @service_method
    def allowed(self) -> dict:
        """Commands this host allows (name -> argv)."""
        return load_allowlist()

    @service_method
    def run(self, name: str, timeout_s: float = 15.0) -> dict:
        """Run one allowlisted command by name; returns exit code and output (truncated)."""
        allow = load_allowlist()
        if name not in allow:
            raise PermissionError(f"[not_allowed] {name!r}; allowed: {sorted(allow)}")
        argv = allow[name]
        if shutil.which(argv[0]) is None:
            raise FileNotFoundError(f"[missing_tool] {argv[0]}")
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=min(max(timeout_s, 1.0), 120.0))
        return {"name": name, "exit_code": proc.returncode, "stdout": proc.stdout[-20000:],
                "stderr": proc.stderr[-4000:]}

    @service_method
    def is_action_command(self, utterance: str) -> dict:
        """Does the utterance start with an action phrase ('turn on the', 'dim the', ...)?"""
        text = " ".join(utterance.lower().split())
        for phrase in sorted(action_phrases(), key=len, reverse=True):
            if text.startswith(phrase + " ") or text == phrase:
                return {"action": True, "phrase": phrase, "target": text[len(phrase):].strip()}
        return {"action": False, "phrase": None, "target": None}
