"""
Locations of Delores data files that live outside the git repository.

Instruction templates, persona files and word lists are kept in a local
documents directory on each host instead of in the repo. Set
DELORES_DOCUMENTS_DIR to point somewhere else; the default is the
/python/documents directory used on every existing host.
"""

import os
from pathlib import Path

DOCUMENTS_DIR: Path = Path(os.environ.get("DELORES_DOCUMENTS_DIR", "/python/documents"))


def document(name: str) -> str:
    """Absolute path (as str) of a file in the documents directory."""
    return str(DOCUMENTS_DIR / name)
