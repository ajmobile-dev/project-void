"""FileUtils: file and text-file helpers.

Consolidates listFiles/listDirectories/readLines/readNlines/rm/mkdir from
_functions.py and generic_stuff/generic_utils.py, the 8-way splitter in
dataset_workspace/file_splitter, and the blank-line cleaner that
dataset_workspace/dataset_explorer only printed as ``sed`` commands.

Every path is resolved under BECK_DATA_ROOT (see common/paths.py).

ai-development (2026-11-27): also replaces custom_libs/os_search_utils.py
(find files by type using the file signature, not the extension) and
bin/tsv2json. The old search walked "/" by default; searches here start
inside the data root.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import itertools
import re

from pegasus.common import BeckService, expose, paths, service_method, unwrap_pyro_bytes, wrap_bytes

SIGNATURES = (  # (prefix test, mime) from os_search_utils.verify_by_signature
    (lambda h: h.startswith(b"\xff\xd8\xff"), "image/jpeg"),
    (lambda h: h.startswith(b"\x89PNG\r\n\x1a\n"), "image/png"),
    (lambda h: h.startswith(b"RIFF") and h[8:12] == b"WEBP", "image/webp"),
    (lambda h: h[:6] in (b"GIF87a", b"GIF89a"), "image/gif"),
    (lambda h: h.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3")), "audio/mpeg"),
    (lambda h: h.startswith(b"RIFF") and h[8:12] == b"WAVE", "audio/wav"),
    (lambda h: h.startswith(b"fLaC"), "audio/flac"),
    (lambda h: h.startswith(b"OggS"), "audio/ogg"),
    (lambda h: h[4:12] in (b"ftypmp42", b"ftypisom", b"ftypmp41"), "video/mp4"),
    (lambda h: h[4:12] == b"ftypqt  ", "video/quicktime"),
    (lambda h: h.startswith(b"\x1a\x45\xdf\xa3"), "video/x-matroska"),
    (lambda h: h.startswith(b"%PDF"), "application/pdf"),
)
TEXT_EXT = {".md": "text/markdown", ".markdown": "text/markdown", ".html": "text/html", ".htm": "text/html",
            ".json": "application/json"}


def sniff_mime(path) -> str | None:
    """MIME type from the file's first bytes; executables and binary blobs return None."""
    import pathlib

    p = pathlib.Path(path)
    with open(p, "rb") as fh:
        head = fh.read(1024)
    if head.startswith((b"\x7fELF", b"MZ")):
        return None
    for test, mime in SIGNATURES:
        if test(head):
            return "video/webm" if mime == "video/x-matroska" and p.suffix.lower() == ".webm" else mime
    try:
        head.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return TEXT_EXT.get(p.suffix.lower(), "text/plain")


def _matches(name: str, pattern: str) -> bool:
    return re.search(pattern, name) is not None


@expose
class FileUtils(BeckService):
    object_id = "pegasus.files"

    @service_method
    def list_files(self, directory: str, pattern: str = r".*$", recursive: bool = False) -> list[str]:
        """List non-hidden files whose name matches a regex (default: all), sorted."""
        root = paths.resolve(directory, must_exist=True)
        it = root.rglob("*") if recursive else root.iterdir()
        return sorted(
            str(p) for p in it if p.is_file() and not p.name.startswith(".") and _matches(p.name, pattern)
        )

    @service_method
    def list_directories(self, directory: str, pattern: str = ".*") -> list[str]:
        """List non-hidden sub-directories whose name matches a regex, sorted."""
        root = paths.resolve(directory, must_exist=True)
        return sorted(
            str(p) for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and _matches(p.name, pattern)
        )

    @service_method
    def read_text(self, path: str, max_chars: int = 1_000_000) -> str:
        """Read a UTF-8 text file (truncated to max_chars)."""
        with open(paths.resolve(path, must_exist=True), encoding="utf-8", errors="replace") as fh:
            return fh.read(max_chars)

    @service_method
    def head(self, path: str, lines: int = 10) -> list[str]:
        """First N lines of a text file, without newlines (old readNlines)."""
        with open(paths.resolve(path, must_exist=True), encoding="utf-8", errors="replace") as fh:
            return [line.rstrip("\n") for line in itertools.islice(fh, max(0, lines))]

    @service_method
    def line_count(self, path: str) -> dict:
        """Count total and blank lines in a text file, streaming."""
        total = blank = 0
        with open(paths.resolve(path, must_exist=True), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                total += 1
                blank += not line.strip()
        return {"path": path, "lines": total, "blank_lines": blank}

    @service_method
    def write_bytes(self, path: str, data) -> dict:
        """Write bytes (raw, serpent-wrapped or base64) to a file under the data root."""
        raw = unwrap_pyro_bytes(data)
        target = paths.resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return {"path": str(target), "bytes": len(raw)}

    @service_method
    def read_bytes(self, path: str) -> dict:
        """Read a file and return it base64-wrapped (serpent's bytes format)."""
        return wrap_bytes(paths.resolve(path, must_exist=True).read_bytes())

    @service_method
    def make_dirs(self, path: str) -> str:
        return str(paths.ensure_dir(path))

    @service_method
    def remove(self, path: str) -> bool:
        """Delete a file or directory inside the data root (never the root itself)."""
        return paths.remove(path)

    @service_method
    def clean_blank_lines(self, path: str, output_path: str | None = None) -> dict:
        """Strip trailing whitespace and drop blank lines, writing a new file.

        Replaces dataset_explorer, which printed ``sed -i 'N,d'`` commands: that
        sed address means "line N to the end of file", so running them would
        have deleted most of the corpus.
        """
        src = paths.resolve(path, must_exist=True)
        dst = paths.resolve(output_path) if output_path else src.with_name(src.stem + ".clean" + src.suffix)
        kept = dropped = 0
        with open(src, encoding="utf-8", errors="replace") as fin, open(dst, "w", encoding="utf-8") as fout:
            for line in fin:
                text = line.rstrip()
                if text.strip():
                    fout.write(text + "\n")
                    kept += 1
                else:
                    dropped += 1
        return {"output": str(dst), "kept_lines": kept, "dropped_blank_lines": dropped}

    @service_method
    def split_file(self, path: str, parts: int = 8, output_dir: str | None = None,
                   drop_blank: bool = True, start_index: int = 1) -> dict:
        """Split a text file into N roughly equal files named <n>.txt.

        Replaces dataset_workspace/file_splitter, which hard-coded eight slices
        and silently dropped the last line of every file (``lines[_7:_end]``
        with ``_end = len(lines) - 1``).
        """
        if parts < 1:
            raise ValueError("[bad_argument] parts must be >= 1")
        src = paths.resolve(path, must_exist=True)
        out = paths.ensure_dir(output_dir or f"{src.parent}/{src.stem}_parts")
        with open(src, encoding="utf-8", errors="replace") as fh:
            lines = [ln.rstrip("\n") for ln in fh]
        if drop_blank:
            lines = [ln for ln in lines if ln.strip()]
        size, extra = divmod(len(lines), parts)
        written, start = [], 0
        for i in range(parts):
            end = start + size + (1 if i < extra else 0)
            target = out / f"{start_index + i}.txt"
            with open(target, "w", encoding="utf-8") as fh:
                fh.writelines(line + "\n" for line in lines[start:end])
            written.append({"path": str(target), "lines": end - start})
            start = end
        return {"source": str(src), "total_lines": len(lines), "files": written}

    @service_method
    def find_by_type(self, directory: str, mime_prefix: str = "image/", limit: int = 500) -> list[dict]:
        """Files whose content signature matches a MIME prefix ('image/', 'audio/wav', 'text/')."""
        root = paths.resolve(directory, must_exist=True)
        out = []
        for p in root.rglob("*"):
            if not p.is_file() or p.name.startswith("."):
                continue
            try:
                mime = sniff_mime(p)
            except OSError:
                continue
            if mime and mime.startswith(mime_prefix):
                st = p.stat()
                out.append({"path": str(p), "mime": mime, "bytes": st.st_size, "modified": st.st_mtime})
                if len(out) >= limit:
                    break
        return sorted(out, key=lambda r: r["path"])

    @service_method
    def tsv_to_records(self, path: str) -> list[dict]:
        """Read a TSV file with a header row as a list of dicts (bin/tsv2json)."""
        import csv

        with open(paths.resolve(path, must_exist=True), encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh, delimiter="\t"))
