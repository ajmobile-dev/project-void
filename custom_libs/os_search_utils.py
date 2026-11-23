#!/usr/bin/env python
from enum import Enum, auto, StrEnum
from typing import Optional
import os
import json
import mimetypes
from enum import StrEnum
from pathlib import Path


# --- 1. Universal JSON Patch (Executes once on app import) ---
def _patch_json_encoder():
    """Patches python's default JSON encoder to look for a custom __json__ hook."""
    old_default = json.JSONEncoder.default

    def new_default(self, obj):
        if hasattr(obj, "__json__"):
            return obj.__json__()
        return old_default(self, obj)

    json.JSONEncoder.default = new_default


_patch_json_encoder()


class FileEncoder(json.JSONEncoder):
    def default(self, obj):
        # Handle the File_ object directly
        if isinstance(obj, File_):
            return {
                "src": str(obj.src),
                "mime_type": str(obj.mime_type),
                "filesize": obj.filesize,
                "created": obj.created,
                "modified": obj.modified,
                "content": getattr(obj, "get_content")() if obj.mime_type in [mime.value for mime in MimeType] else ""

            }
        # Catch-all for individual Path objects if they appear elsewhere
        if isinstance(obj, Path):
            return str(obj)
        # Catch-all for generic Enums
        if isinstance(obj, Enum):
            return obj.value

        return super().default(obj)

# --- 2. Permitted Gemma Multi-Modal MimeTypes ---
class MimeType(StrEnum):
    # Document / Text data
    TEXT_PLAIN = "text/plain"
    TEXT_MARKDOWN = "text/markdown"
    TEXT_HTML = "text/html"
    APPLICATION_JSON = "application/json"

    # Visual layers
    IMAGE_JPEG = "image/jpeg"
    IMAGE_PNG = "image/png"
    IMAGE_WEBP = "image/webp"
    IMAGE_GIF = "image/gif"

    # Audio waves
    AUDIO_MPEG = "audio/mpeg"
    AUDIO_WAV = "audio/wav"
    AUDIO_FLAC = "audio/flac"
    AUDIO_OGG = "audio/ogg"

    # Video clips
    VIDEO_MP4 = "video/mp4"
    VIDEO_WEBM = "video/webm"
    VIDEO_MKV = "video/x-matroska"
    VIDEO_QUICKTIME = "video/quicktime"


# --- 3. Custom Multimodal File Container ---
class File_:
    def __init__(self, src: Path, mime_type: MimeType):
        self.src: Path = src
        self.mime_type: MimeType = mime_type

        # Safely pull filesystem metadata details via a single internal stat hit
        try:
            stat = src.stat()
            self.filesize: int = stat.st_size
            self.created: float = stat.st_ctime
            self.modified: float = stat.st_mtime
        except Exception:
            self.filesize = 0
            self.created = 0.0
            self.modified = 0.0

    @staticmethod
    def verify_by_signature(src: Path) -> MimeType | None:
        """Reads file byte headers to securely enforce authorized LLM target files."""
        try:
            with open(src, "rb") as f:
                header = f.read(12)

            # Drop dangerous binary executables cleanly before evaluating anything else
            if header.startswith(b"\x7fELF") or header.startswith(b"MZ"):
                return None

            # --- Image Processing Signatures ---
            if header.startswith(b"\xff\xd8\xff"):
                return MimeType.IMAGE_JPEG
            if header.startswith(b"\x89PNG\r\n\x1a\n"):
                return MimeType.IMAGE_PNG
            if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
                return MimeType.IMAGE_WEBP
            if header.startswith(b"GIF87a") or header.startswith(b"GIF89a"):
                return MimeType.IMAGE_GIF

            # --- Audio Processing Signatures ---
            if header.startswith(b"ID3") or header.startswith(b"\xff\xfb") or header.startswith(b"\xff\xf3"):
                return MimeType.AUDIO_MPEG
            if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
                return MimeType.AUDIO_WAV
            if header.startswith(b"fLaC"):
                return MimeType.AUDIO_FLAC
            if header.startswith(b"OggS"):
                return MimeType.AUDIO_OGG

            # --- Video Processing Signatures ---
            if header[4:12] in (b"ftypmp42", b"ftypisom", b"ftypmp41"):
                return MimeType.VIDEO_MP4
            if header.startswith(b"\x1a\x45\xdf\xa3"):  # EBML Container (MKV/WebM)
                mime, _ = mimetypes.guess_type(src)
                return MimeType.VIDEO_WEBM if mime == "video/webm" else MimeType.VIDEO_MKV
            if header[4:12] == b"ftypqt  ":
                return MimeType.VIDEO_QUICKTIME

            # --- Strict Text Formatting Validation ---
            try:
                with open(src, "r", encoding="utf-8") as f:
                    f.read(1024)  # Ensure chunk reads natively without encoding errors

                ext = src.suffix.lower()
                if ext in (".md", ".markdown"):
                    return MimeType.TEXT_MARKDOWN
                elif ext in (".html", ".htm"):
                    return MimeType.TEXT_HTML
                elif ext == ".json":
                    return MimeType.APPLICATION_JSON
                return MimeType.TEXT_PLAIN
            except UnicodeDecodeError:
                return None  # Rejects binary raw fragments masked as basic .txt strings

        except Exception:
            return None

    def get_content(self) -> str | list[int]:
        """Loads contents into string text or integer byte structures ready for json."""
        if "text" in self.mime_type or self.mime_type == MimeType.APPLICATION_JSON:
            return self.src.read_text(encoding="utf-8", errors="replace")
        return list(self.src.read_bytes())

    def __json__(self) -> dict:
        """Just-In-Time evaluation executed strictly when dumping files to JSON."""
        try:
            content_payload = self.get_content()
        except Exception as e:
            content_payload = f"ERROR: Could not read file content. {str(e)}"

        return {
            "src": str(self.src),
            "mime_type": str(self.mime_type),
            "filesize": self.filesize,
            "created": self.created,
            "modified": self.modified,
            "content": content_payload
        }


# --- 4. Main Isolation Directory Crawling Engine ---
def _files(root: str = "/") -> list[File_]:
    """Safely indexes the file system without crossing mount points or parsing loops."""
    found_files: list[File_] = []
    root_path = Path(root)

    # Core virtual Linux subsystem configurations that throw errors or cause infinite traps
    EXCLUDED_DIRS = {
        "/proc", "/sys", "/dev", "/run", "/snap", "/var/lib/docker",
        "/var/run", "/tmp", "/var/tmp", "/lost+found"
    }
    NETWORK_FS_TYPES = {"nfs", "nfs4", "cifs", "smb3", "vboxsf"}

    # Dynamically extract mounted network partitions
    network_mounts: set[str] = set()
    try:
        with open("/proc/mounts", "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3 and parts[2] in NETWORK_FS_TYPES:
                    network_mounts.add(parts[1])
    except Exception:
        pass

    for dirpath, dirnames, filenames in os.walk(root_path):
        if dirpath in EXCLUDED_DIRS or dirpath in network_mounts:
            dirnames.clear()
            continue

        # Modify subfolders dynamically to drop subsystem layouts and external storage boundaries
        valid_dirs = []
        for d in dirnames:
            full_dir_path = Path(dirpath) / d
            try:
                is_excluded = str(full_dir_path) in EXCLUDED_DIRS or str(full_dir_path) in network_mounts

                # Check for boundary isolation via is_mount()
                if is_excluded or full_dir_path.is_mount():
                    continue

                valid_dirs.append(d)
            except Exception:
                continue

        dirnames[:] = valid_dirs

        for filename in filenames:
            full_path = Path(dirpath) / filename
            try:
                if full_path.is_file() and not full_path.is_symlink():
                    verified_type = File_.verify_by_signature(full_path)
                    if verified_type:
                        found_files.append(File_(full_path, verified_type))
            except (PermissionError, FileNotFoundError):
                continue

    return found_files


# --- 5. Targeted MimeType Extraction Engine ---
def find_find_mimetype(target_mime: MimeType, root: str = "/") -> list[File_]:
    """Crawls storage looking strictly for files matching the requested target MimeType."""
    matched_files: list[File_] = []
    root_path = Path(root)

    EXCLUDED_DIRS = {
        "/proc", "/sys", "/dev", "/run", "/snap", "/var/lib/docker",
        "/var/run", "/tmp", "/var/tmp", "/lost+found"
    }
    NETWORK_FS_TYPES = {"nfs", "nfs4", "cifs", "smb3", "vboxsf"}

    network_mounts: set[str] = set()
    try:
        with open("/proc/mounts", "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3 and parts[2] in NETWORK_FS_TYPES:
                    network_mounts.add(parts[1])
    except Exception:
        pass

    for dirpath, dirnames, filenames in os.walk(root_path):
        if dirpath in EXCLUDED_DIRS or dirpath in network_mounts:
            dirnames.clear()
            continue

        valid_dirs = []
        for d in dirnames:
            full_dir_path = Path(dirpath) / d
            try:
                is_excluded = str(full_dir_path) in EXCLUDED_DIRS or str(full_dir_path) in network_mounts
                if is_excluded or full_dir_path.is_mount():
                    continue
                valid_dirs.append(d)
            except Exception:
                continue

        dirnames[:] = valid_dirs

        for filename in filenames:
            full_path = Path(dirpath) / filename
            try:
                if full_path.is_file() and not full_path.is_symlink():
                    verified_type = File_.verify_by_signature(full_path)

                    # High-speed early evaluation short-circuit
                    if verified_type == target_mime:
                        matched_files.append(File_(full_path, verified_type))
            except (PermissionError, FileNotFoundError):
                continue

    return matched_files


# 1. Define the Java-style Enum equivalents
class FileType(Enum):
    FILE = auto()
    DIR = auto()
    SYMLINK = auto()
    PIPE = auto()
    SOCKET = auto()
    BLOCK = auto()
    CHAR = auto()



def list_all(root_dir: str, search_type: FileType) -> list[Path]:
    """
    Safely crawls the filesystem starting from root_dir.
    Replicates the safe `-xdev` concept by skipping virtual kernel
    filesystems, broken/circular symlinks, and distinct storage mounts.
    """
    results: list[Path] = []
    start_path = Path(root_dir).resolve()

    # Track the starting device ID to replicate the safe -xdev / -mount bash behavior
    try:
        start_dev = start_path.stat().st_dev
    except OSError:
        return results  # Return empty if root directory is unreadable

    # Python alternative to 'prune': Explict paths to skip on a Linux system
    problematic_dirs = {
        Path("/proc"), Path("/sys"), Path("/dev"),
        Path("/tmp"), Path("/run"), Path("/var/run")
    }

    # os.walk is preferred over path.rglob here because it allows us to
    # dynamically mutate 'dirnames' in-place to safely prune folders before crawling them.
    for current_root, dirnames, filenames in os.walk(start_path, followlinks=False):
        current_path = Path(current_root)

        # --- SAFE BOUNDARY CHECKS (Replicating our safe Bash rules) ---

        # 1. Prune explicitly problematic system paths
        if current_path in problematic_dirs:
            dirnames.clear()  # Clear subdirectories so os.walk skips descending into them
            continue

        # 2. Replicate "-xdev": Skip crossing into separate device mounts
        try:
            if current_path.stat().st_dev != start_dev:
                dirnames.clear()
                continue
        except OSError:
            dirnames.clear()
            continue

        # --- MATCHING EVALUATION ---

        # Gather all items in the current directory to evaluate them against our Enum
        # (os.walk separates files and directories, we evaluate both)
        all_items = [current_path / d for d in dirnames] + [current_path / f for f in filenames]

        for item in all_items:
            try:
                # We use lstat() instead of stat() so we can check the status of
                # a symbolic link itself, rather than what the link points to.
                stat_info = item.lstat()
                mode = stat_info.st_mode

                # Use standard os.path/stat macro matching against the Enum criteria
                match search_type:
                    case FileType.FILE if os.path.getsize(item) >= 0 and not os.path.islink(item) and not os.path.isdir(
                        item):
                        # Simple fallback logic: standard files aren't links, dirs, or special blocks
                        if not (os.path.islink(item) or os.path.isdir(item)):
                            results.append(item)
                    case FileType.DIR if os.path.isdir(item) and not os.path.islink(item):
                        results.append(item)
                    case FileType.SYMLINK if os.path.islink(item):
                        results.append(item)
                    case FileType.PIPE if os.path.stat.S_ISFIFO(mode):
                        results.append(item)
                    case FileType.SOCKET if os.path.stat.S_ISSOCK(mode):
                        results.append(item)
                    case FileType.BLOCK if os.path.stat.S_ISBLK(mode):
                        results.append(item)
                    case FileType.CHAR if os.path.stat.S_ISCHR(mode):
                        results.append(item)

            except OSError:
                # Safely ignore permission denied errors or broken system file paths
                continue

    return results






# --- Example Usage Examples ---
# files = list_all("/", FileType.FILE)
# symlinks = list_all("/usr/bin", FileType.SYMLINK)


