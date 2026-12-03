"""Local desktop bootstrap. The Linux login that owns void-chat can open its moderator window."""
import asyncio
import fcntl
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time


def address(port):
    # Abstract sockets disappear when their process exits, including after a crash.
    return f"\0void-chat-desktop.{os.getuid()}.{port}"


def same_user(sock):
    credentials = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", credentials)[1] == os.getuid()


async def listen(port, issue_session):
    async def connect(reader, writer):
        try:
            if same_user(writer.get_extra_info("socket")):
                session = issue_session()
                if session:
                    writer.write((session + "\n").encode("ascii"))
                    await writer.drain()
        finally:
            writer.close()
    return await asyncio.start_unix_server(connect, path=address(port))


def acquire_session(port):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect(address(port))
        if not same_user(sock):
            raise RuntimeError("The local chat process belongs to a different Linux user.")
        with sock.makefile("rb") as stream:
            token = stream.readline(128).strip().decode("ascii")
        if len(token) != 43 or not all(c.isalnum() or c in "-_" for c in token):
            raise RuntimeError("The chat service could not open Andy’s moderator session.")
        return token


def window_open(port):
    state = Path(os.environ.get("VOID_CHAT_STATE", Path.home() / ".local/state/void-chat")).expanduser()
    try:
        with (state / f"window-{port}.lock").open() as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except FileNotFoundError:
        pass
    return False


def start_or_reuse(port):
    state = Path(os.environ.get("VOID_CHAT_STATE", Path.home() / ".local/state/void-chat")).expanduser()
    if not (state / "participants.json").is_file():
        raise RuntimeError("Initialize the room once in a private terminal with /python/bin/void-mcp-chat.start.")
    with (state / "desktop-start.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if port == 8010 and window_open(port):
            unit = "void_mcp_server.service"
            if subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode:
                subprocess.run(["systemctl", "--no-ask-password", "start", unit], timeout=30)
        try:
            return acquire_session(port)
        except ConnectionRefusedError:
            pass
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError(f"Port {port} is already in use. If the previous chat server is running, stop it once and reopen Void Moderator.")
        hostname = os.environ.get("VOID_CHAT_HOSTNAME", "chat.root-ajmobile.com")
        path = state / "desktop-server.log"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab") as log:
            child = subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("void_chat_server.py")), "serve",
                 "--host", "127.0.0.1", "--port", str(port), "--public-url", f"https://{hostname}"],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        for _ in range(300):
            if child.poll() is not None:
                raise RuntimeError(f"Chat startup failed. See {path}.")
            try:
                return acquire_session(port)
            except ConnectionRefusedError:
                time.sleep(0.1)
        child.terminate()
        raise RuntimeError(f"Chat startup timed out. See {path}.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--watch-window"]:
        while window_open(8010):
            time.sleep(0.5)
        sys.exit(0)
    if sys.stdout.isatty():
        sys.exit("Open Void Moderator from the applications menu.")
    try:
        print(start_or_reuse(int(os.environ.get("VOID_CHAT_PORT", "8010"))))
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
