#!/usr/bin/env python3
"""Restore /python/core_models from core_models.list (in git) and core_models.sources.

core_models/ is far too big for git (132 GB on zeus), so git keeps the list of files
(core_models.list) and where each folder comes from on Hugging Face (core_models.sources).
This script compares the list with what is on disk and downloads what is missing.

    python3 prerequired_scripts/fetch_core_models.py                 # report only: present, missing, sizes
    python3 prerequired_scripts/fetch_core_models.py --download      # download every missing file
    python3 prerequired_scripts/fetch_core_models.py --download --only gemma-4-e2b,functiongemma
    python3 prerequired_scripts/fetch_core_models.py --update-list   # rewrite core_models.list from disk

Gated repos (CodeGemma) need `hf auth login` and the licence accepted on the model page.
Downloads go through huggingface_hub (installed by the setup-prereqs scripts), so Xet and
resumable downloads apply. The token is never read or printed by this script.

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.request

REPO = pathlib.Path(os.environ.get("REPO") or pathlib.Path(__file__).resolve().parents[1])
MODELS = pathlib.Path(os.environ.get("CORE_MODELS_DIR", REPO / "core_models"))
LIST = REPO / "core_models.list"
SOURCES = REPO / "core_models.sources"
LIST_PREFIX = "/python/core_models/"   # paths in core_models.list are written for the hosts


def read_list() -> list[str]:
    """Paths relative to core_models/, from core_models.list."""
    out = []
    for line in LIST.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        out.append(line[len(LIST_PREFIX):] if line.startswith(LIST_PREFIX) else line.lstrip("/"))
    return out


def read_sources() -> tuple[dict[str, str], dict[str, str]]:
    folders, files = {}, {}
    for raw in SOURCES.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if parts[0] == "file" and len(parts) == 3:
            files[parts[1]] = parts[2]
        elif len(parts) == 2:
            folders[parts[0]] = parts[1]
        else:
            sys.exit(f"bad line in {SOURCES.name}: {raw!r}")
    return folders, files


def repo_for(rel: str, folders: dict[str, str], files: dict[str, str]) -> tuple[str | None, str]:
    """(repo id, file name inside the repo) for a path relative to core_models/."""
    if rel in files:
        return files[rel], rel.rsplit("/", 1)[1]
    folder, _, name = rel.rpartition("/")
    return folders.get(folder), name


def remote_sizes(repo: str) -> dict[str, int]:
    """File sizes in a public repo (empty for gated or unreachable repos)."""
    try:
        with urllib.request.urlopen(f"https://huggingface.co/api/models/{repo}?blobs=true", timeout=30) as r:
            data = json.load(r)
        return {s["rfilename"]: int(s.get("size") or 0) for s in data.get("siblings", [])}
    except Exception:
        return {}


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--download", action="store_true", help="download the missing files")
    ap.add_argument("--only", default="", help="comma-separated substrings: only paths containing one of them")
    ap.add_argument("--update-list", action="store_true", help="rewrite core_models.list from the files on disk")
    args = ap.parse_args()

    if args.update_list:
        found = sorted(str(p.relative_to(MODELS)) for p in MODELS.rglob("*") if p.is_file() and ".cache" not in p.parts)
        LIST.write_text("".join(f"{LIST_PREFIX}{f}\n" for f in found), encoding="utf-8")
        print(f"wrote {LIST} ({len(found)} files from {MODELS})")
        return 0

    wanted = read_list()
    if args.only:
        keys = [k.strip() for k in args.only.split(",") if k.strip()]
        wanted = [w for w in wanted if any(k in w for k in keys)]
    folders, files = read_sources()
    sizes: dict[str, dict[str, int]] = {}
    missing, unknown, present = [], [], 0
    for rel in wanted:
        repo, name = repo_for(rel, folders, files)
        if repo is None:
            unknown.append(rel)
            continue
        if (MODELS / rel).is_file():
            present += 1
            continue
        if repo not in sizes:
            sizes[repo] = remote_sizes(repo)
        missing.append((rel, repo, name, sizes[repo].get(name, 0)))

    print(f"core_models: {MODELS}  listed {len(wanted)}  present {present}  missing {len(missing)}"
          f"  no source {len(unknown)}")
    total = sum(m[3] for m in missing)
    for rel, repo, _name, size in missing:
        print(f"  missing  {rel}  <- {repo}  {human(size) if size else '(size unknown: gated or offline)'}")
    for rel in unknown:
        print(f"  NO SOURCE in {SOURCES.name}: {rel}")
    if missing:
        print(f"to download: {human(total)} (known sizes only); free space at {MODELS.parent}: "
              f"{human(os.statvfs(MODELS.parent).f_bavail * os.statvfs(MODELS.parent).f_frsize)}")
    if not args.download or not missing:
        if missing:
            print("run again with --download to fetch them")
        return 0 if not unknown else 1

    try:
        from huggingface_hub import hf_hub_download
    except ImportError:
        sys.exit("huggingface_hub is not installed in this Python (run bin/setup-prereqs.sh, or use the venv's python)")
    failed = 0
    for rel, repo, name, _size in missing:
        target = MODELS / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f"downloading {repo}/{name} -> {target}")
        try:
            hf_hub_download(repo_id=repo, filename=name, local_dir=str(target.parent))
        except Exception as exc:  # keep going; report at the end
            failed += 1
            hint = " (gated: run `hf auth login` and accept the licence)" if "401" in str(exc) or "403" in str(exc) else ""
            print(f"  FAILED {rel}: {type(exc).__name__}: {str(exc).splitlines()[0][:160]}{hint}")
    print(f"done: {len(missing) - failed} downloaded, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
