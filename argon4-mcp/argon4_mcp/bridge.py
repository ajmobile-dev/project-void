"""Real-time non-blocking subprocess & PTY shell execution bridge."""

from __future__ import annotations

import asyncio
import os
import signal
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable


@dataclass(slots=True)
class ExecutionResult:
    command: str
    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int
    timed_out: bool = False
    dry_run: bool = False
    cwd: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class ShellBridge:
    """Executes bash commands with separated non-blocking stdin/stdout/stderr streams."""

    def __init__(
        self,
        shell: str = "/bin/bash",
        cwd: str | Path | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.shell = shell
        self.cwd = str(Path(cwd).resolve()) if cwd else os.getcwd()
        self.timeout_seconds = timeout_seconds

    async def execute(
        self,
        command: str,
        *,
        stdin_text: str = "",
        dry_run: bool = False,
        timeout: float | None = None,
        on_stdout: Callable[[str], None] | None = None,
        on_stderr: Callable[[str], None] | None = None,
    ) -> ExecutionResult:
        """Spawn bash subprocess and stream stdout/stderr concurrently without deadlocking."""
        start = time.perf_counter()
        args = [self.shell, "-n", "-c", command] if dry_run else [self.shell, "-c", command]
        effective_timeout = timeout if timeout is not None else self.timeout_seconds

        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.cwd,
            start_new_session=True,
        )

        if proc.stdin is not None:
            if stdin_text:
                proc.stdin.write(stdin_text.encode("utf-8"))
                await proc.stdin.drain()
            proc.stdin.close()

        stdout_chunks: list[str] = []
        stderr_chunks: list[str] = []

        async def _pump(
            stream: asyncio.StreamReader | None,
            sink: list[str],
            callback: Callable[[str], None] | None,
        ) -> None:
            if stream is None:
                return
            while True:
                line = await stream.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace")
                sink.append(decoded)
                if callback is not None:
                    callback(decoded)

        timed_out = False
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    _pump(proc.stdout, stdout_chunks, on_stdout),
                    _pump(proc.stderr, stderr_chunks, on_stderr),
                    proc.wait(),
                ),
                timeout=effective_timeout,
            )
        except asyncio.TimeoutError:
            timed_out = True
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            await proc.wait()
            stderr_chunks.append(f"\n[argon4-mcp] Process terminated after {effective_timeout:.1f}s timeout.\n")

        duration_ms = int((time.perf_counter() - start) * 1000)
        return ExecutionResult(
            command=command,
            stdout="".join(stdout_chunks),
            stderr="".join(stderr_chunks),
            exit_code=proc.returncode if proc.returncode is not None else 124,
            duration_ms=duration_ms,
            timed_out=timed_out,
            dry_run=dry_run,
            cwd=self.cwd,
        )
