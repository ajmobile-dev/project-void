"""void_runtime: llama-server and the gemma4_server broker for the Void desk (docs/void-desk.md).

    rt = Runtime()                    # reads configs/init.void-desk.json
    rt.start(progress=print)          # llama-server (unless one is already healthy on the URL), then the broker
    rt.broker_uri                     # PYRO:void-desk@127.0.0.1:3190
    rt.switch("gemma-4-26B-A4B-it-UD-Q3_K_M.gguf")   # restart llama-server on another GGUF; the broker stays
    rt.stop()

Both children run in their own process group and get SIGTERM if this process dies (PR_SET_PDEATHSIG), so closing
the desk never leaves a 17 GB model behind. PDEATHSIG fires when the *thread* that forked the child exits, so every
child is started from one long-lived spawner thread, never from the caller's (possibly short-lived) thread. Logs: ~/.local/state/gideon-desk/void-llama.log and void-broker.log.
"""

from __future__ import annotations

import ctypes
import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import requests

ROOT = Path("/python")
CONFIG = Path(os.environ.get("VOID_DESK_CONFIG") or ROOT / "configs" / "init.void-desk.json")
STATE = Path.home() / ".local/state/gideon-desk"
THINKING_FILE = STATE / "void-thinking.json"     # {"budget": N}: the Void desk's thinking level, kept across starts


def load_thinking_budget() -> int:
    try:
        return int(json.loads(THINKING_FILE.read_text()).get("budget", -1))
    except (OSError, ValueError, TypeError, AttributeError):
        return -1


def save_thinking_budget(budget: int) -> None:
    try:
        THINKING_FILE.parent.mkdir(parents=True, exist_ok=True)
        THINKING_FILE.write_text(json.dumps({"budget": int(budget)}))
    except OSError:
        pass
BUNDLED_LLAMA = Path("/ajmobile/android-studio/plugins/gemini/resources/llamacpp/llama-server")
SKIP = ("mmproj", "mtp-", "imatrix")      # GGUF files that are not chat models

Progress = Callable[[str], None]


class RuntimeError_(RuntimeError):
    pass


def _die_with_parent() -> None:
    """In the child, before exec: own process group, SIGTERM when the desk goes away."""
    os.setsid()
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)   # PR_SET_PDEATHSIG
    except OSError:
        pass


def model_name(filename: str) -> str:
    """gemma-4-26B-A4B-it-UD-Q4_K_M.gguf -> Gemma 4 26B A4B · UD-Q4_K_M"""
    stem = filename.removesuffix(".gguf").removesuffix("-it")
    base, _, quant = stem.partition("-it-")
    pretty = base.replace("gemma-4-", "Gemma 4 ").replace("-", " ")
    return f"{pretty} · {quant}" if quant else pretty


class Runtime:
    def __init__(self, config: Path | str | None = None) -> None:
        self.config_path = Path(config or CONFIG)
        self.config = json.loads(self.config_path.read_text())
        self.desk = self.config.get("void_desk") or {}
        self.url = self.config.get("llama_server_url", "http://127.0.0.1:8090").rstrip("/")
        self.host = self.config.get("host", "127.0.0.1")
        self.port = int(self.config.get("port", 3190))
        self.name = self.config.get("server_name", "void-desk")
        self.models_dir = Path(self.desk.get("models_dir") or "/gguf_models")
        self.model = self.desk.get("model") or ""
        self.llama: subprocess.Popen | None = None
        self.broker: subprocess.Popen | None = None
        self.adopted = False          # a llama-server we did not start: never stopped or switched by us
        self.remote = bool(self.desk.get("remote"))   # llama-server on another machine (void_desk.remote)
        # llama-server's --reasoning-budget: tokens of thinking per reply, -1 for no limit. The broker asks for
        # thinking on every request and its interface is frozen, so the level is set here, server-wide (12-16).
        self.thinking_budget = load_thinking_budget()
        self.lock = threading.RLock()
        self._spawns: queue.Queue = queue.Queue()
        threading.Thread(target=self._spawner, name="void-runtime-spawner", daemon=True).start()
        STATE.mkdir(parents=True, exist_ok=True)

    def _spawner(self) -> None:
        """Lives as long as the process: the parent thread of every child (see PR_SET_PDEATHSIG above)."""
        while True:
            cmd, log, reply = self._spawns.get()
            try:
                reply.put(self._popen(cmd, log))
            except Exception as exc:   # noqa: BLE001 - handed back to the caller
                reply.put(exc)

    # ---- facts ------------------------------------------------------------
    @property
    def broker_uri(self) -> str:
        return f"PYRO:{self.name}@{self.host}:{self.port}"

    def models(self) -> list[dict[str, str]]:
        """Chat GGUFs under models_dir, as ACP models: modelId is the file name. Remote: the one it has loaded."""
        if self.remote:
            loaded = self.loaded_model() or self.model or "remote model"
            self.model = loaded
            return [{"modelId": loaded, "name": f"{model_name(loaded)} (remote)"}]
        found = {}
        for path in sorted(self.models_dir.rglob("*.gguf")):
            n = path.name
            skip = any(s in n.lower() for s in SKIP) or "-of-0" in n   # split parts: only their first file
            if skip and not n.endswith("-00001-of-00002.gguf"):
                continue
            found.setdefault(n, {"modelId": n, "name": model_name(n)})
        return list(found.values())

    def model_path(self, model: str) -> Path:
        for path in self.models_dir.rglob(model):
            if path.name == model:
                return path
        raise RuntimeError_(f"model {model} is not in {self.models_dir}")

    def llama_binary(self) -> str:
        for candidate in (os.environ.get("VOID_LLAMA_SERVER"), self.desk.get("llama_server"),
                          shutil.which("llama-server"), str(BUNDLED_LLAMA)):
            if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
                return candidate
        raise RuntimeError_("no llama-server found: set $VOID_LLAMA_SERVER or void_desk.llama_server")

    def healthy(self) -> bool:
        try:
            return requests.get(self.url + "/health", timeout=2).status_code == 200
        except requests.RequestException:
            return False

    def loaded_model(self) -> str:
        """The GGUF file name llama-server has loaded ('' if it does not say)."""
        try:
            props = requests.get(self.url + "/props", timeout=3).json()
            return Path(props.get("model_path") or "").name
        except (requests.RequestException, ValueError):
            return ""

    def broker_up(self) -> bool:
        """The broker answers a Pyro call (its port opens before the daemon serves, so a TCP check is not enough)."""
        try:
            with socket.create_connection((self.host, self.port), timeout=1):
                pass
        except OSError:
            return False
        import Pyro5.api
        import Pyro5.errors
        try:
            with Pyro5.api.Proxy(self.broker_uri) as proxy:
                proxy._pyroTimeout = 5
                proxy._pyroBind()
                return True
        except Pyro5.errors.PyroError:
            return False

    # ---- lifecycle --------------------------------------------------------
    def start(self, model: str | None = None, progress: Progress = lambda _: None, timeout: float = 900) -> None:
        with self.lock:
            if model:
                self.model = model
            if self.remote and not self.healthy():
                raise RuntimeError_(f"the remote llama-server at {self.url} is not answering")
            if self.healthy() and not self.llama:
                self.adopted = True
                self.model = self.loaded_model() or self.model
                progress(f"Using the llama-server already on {self.url} ({self.model or 'unknown model'})")
            elif not self.llama:
                self._start_llama(progress, timeout)
            if not self.broker_up():
                self._start_broker(progress, timeout)

    def switch(self, model: str, progress: Progress = lambda _: None, timeout: float = 900) -> None:
        """Load another GGUF. The broker keeps its llama-server URL, so only llama-server restarts."""
        with self.lock:
            if model == self.model and self.healthy():
                return
            if self.adopted:
                raise RuntimeError_("llama-server was started outside the desk; switch models there")
            self.model_path(model)
            self._stop(self.llama)
            self.llama = None
            self.model = model
            self._start_llama(progress, timeout)

    def set_thinking_budget(self, budget: int, progress: Progress = lambda _: None, timeout: float = 900) -> None:
        """Restart llama-server with another thinking budget (the model reloads; the broker stays)."""
        with self.lock:
            budget = int(budget)
            if budget == self.thinking_budget and self.healthy():
                return
            if self.adopted or self.remote:
                raise RuntimeError_("llama-server was started outside the desk; set its --reasoning-budget there")
            self.thinking_budget = budget
            save_thinking_budget(budget)
            if self.llama:
                self._stop(self.llama)
                self.llama = None
                self._start_llama(progress, timeout)

    def stop(self) -> None:
        with self.lock:
            self._stop(self.broker)
            self._stop(self.llama)
            self.broker = self.llama = None

    # ---- children ---------------------------------------------------------
    def _start_llama(self, progress: Progress, timeout: float) -> None:
        if not self.model:
            raise RuntimeError_("no model chosen")
        path = self.model_path(self.model)
        port = self.url.rsplit(":", 1)[-1]
        cmd = [self.llama_binary(), "-m", str(path), "--host", "127.0.0.1", "--port", port,
               "-c", str(self.desk.get("ctx", 32768)), "-t", str(self.desk.get("threads", max(1, (os.cpu_count() or 2) // 2))),
               "-ngl", str(self.desk.get("gpu_layers", 0)), "--jinja", "--alias", path.name]
        if not int(self.desk.get("gpu_layers", 0)):
            # CPU only. The bundled build has a Vulkan backend: left to itself it puts compute buffers on the GPU the
            # desk window already uses (2 GB Quadro M600M) and segfaults when that allocation fails.
            cmd += ["-dev", "none"]
        mmproj = self.desk.get("mmproj")
        cmd += ["--mmproj", mmproj] if mmproj else ["--no-mmproj"]
        cmd += [str(a) for a in self.desk.get("extra_args") or []]
        if self.thinking_budget >= 0:
            cmd += ["--reasoning-budget", str(self.thinking_budget)]
        progress(f"Loading {model_name(path.name)} in llama-server…")
        self.llama = self._spawn(cmd, "void-llama.log")
        self._wait(lambda: self.healthy(), self.llama, "llama-server", timeout, progress)
        progress(f"{model_name(path.name)} is loaded")

    def _start_broker(self, progress: Progress, timeout: float) -> None:
        cmd = [str(ROOT / ".venv/bin/python"), str(ROOT / "bin" / "gemma-server.start"),
               "-c", str(self.config_path), "-mxt", "1024"]
        progress("Starting the gemma4_server broker…")
        self.broker = self._spawn(cmd, "void-broker.log")
        self._wait(self.broker_up, self.broker, "the broker", timeout, progress)
        progress(f"Broker ready at {self.broker_uri}")

    def _spawn(self, cmd: list[str], log: str) -> subprocess.Popen:
        reply: queue.Queue = queue.Queue()
        self._spawns.put((cmd, log, reply))
        result = reply.get()
        if isinstance(result, Exception):
            raise result
        return result

    def _popen(self, cmd: list[str], log: str) -> subprocess.Popen:
        env = dict(os.environ, PYTHONPATH="/python/custom_libs", PYTHONUNBUFFERED="1")
        for name in ("VK_DRIVER_FILES", "VK_ICD_FILENAMES", "QTWEBENGINE_REMOTE_DEBUGGING", "QTWEBENGINE_CHROMIUM_FLAGS"):
            env.pop(name, None)   # the desk window's settings, not the model's
        out = open(STATE / log, "ab", buffering=0)   # noqa: SIM115 - the child keeps it
        out.write(f"\n==== {time.strftime('%F %T')} {' '.join(cmd)}\n".encode())
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env,
                                cwd=str(ROOT), preexec_fn=_die_with_parent)   # noqa: PLW1509

    @staticmethod
    def _wait(ready: Callable[[], bool], proc: subprocess.Popen, what: str, timeout: float,
              progress: Progress) -> None:
        end = time.monotonic() + timeout
        last = time.monotonic()
        while not ready():
            if proc.poll() is not None:
                raise RuntimeError_(f"{what} exited with code {proc.returncode}; see ~/.local/state/gideon-desk")
            if time.monotonic() > end:
                raise RuntimeError_(f"{what} did not come up in {timeout:.0f} s")
            if time.monotonic() - last > 15:
                progress(f"Still waiting for {what}…")
                last = time.monotonic()
            time.sleep(0.5)

    @staticmethod
    def _stop(proc: subprocess.Popen | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(10)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass
