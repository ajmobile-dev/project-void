"""Interactive command step-through, dry-run validation, sandboxing, and failure diagnostics."""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import asdict, dataclass, field
from typing import Any

from .bridge import ExecutionResult, ShellBridge

DANGEROUS_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f|\brm\s+-rf\b"), "Recursive forced deletion detected."),
    (re.compile(r"\bmkfs\b|\bdd\s+if="), "Raw block-device write operation detected."),
    (re.compile(r":\(\)\s*\{\s*:\|:\s*&\s*\};:"), "Fork-bomb pattern detected."),
    (re.compile(r"\b(shutdown|reboot|halt|poweroff)\b"), "System power-state mutation detected."),
    (re.compile(r"\bcurl\b.*\|\s*(ba)?sh\b"), "Piping remote script directly into shell."),
]

_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")


@dataclass(slots=True)
class DebugReport:
    command: str
    syntax_valid: bool
    safety_warnings: list[str]
    pipeline_stages: list[str]
    execution: ExecutionResult | None
    model_feedback_prompt: str | None
    sandbox_mode: str = "block_dangerous"
    sandbox_violations: list[str] = field(default_factory=list)
    blocked: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.execution is not None:
            payload["execution"] = self.execution.to_dict()
        return payload


class ShellDebugger:
    """Validates bash pipelines, enforces sandbox rules, and formats error traces for LLM repair."""

    def __init__(
        self,
        bridge: ShellBridge,
        *,
        sandbox_mode: str = "block_dangerous",
        allowed_commands: list[str] | None = None,
    ) -> None:
        self.bridge = bridge
        self.sandbox_mode = sandbox_mode
        self.allowed_commands = set(allowed_commands or [])

    def inspect_safety(self, command: str) -> list[str]:
        warnings: list[str] = []
        for pattern, message in DANGEROUS_PATTERNS:
            if pattern.search(command):
                warnings.append(message)
        return warnings

    def split_pipeline(self, command: str) -> list[str]:
        try:
            lexer = shlex.shlex(command, posix=True, punctuation_chars="|&;")
            lexer.whitespace_split = True
            tokens = list(lexer)
        except ValueError:
            return [command.strip()]

        stages: list[str] = []
        current: list[str] = []
        for token in tokens:
            if token in {"|", "&&", "||", ";", "&"}:
                if current:
                    stages.append(" ".join(current))
                    current = []
            else:
                current.append(token)
        if current:
            stages.append(" ".join(current))
        return stages

    def inspect_sandbox(self, stages: list[str]) -> list[str]:
        """Enforce allowlist rules when sandbox_mode == 'strict_allowlist'."""
        if self.sandbox_mode != "strict_allowlist" or not self.allowed_commands:
            return []

        violations: list[str] = []
        for stage in stages:
            try:
                tokens = shlex.split(stage, posix=True)
            except ValueError:
                tokens = stage.split()
            cmd_token = None
            for tok in tokens:
                if _ENV_ASSIGN_RE.match(tok):
                    continue
                cmd_token = os.path.basename(tok)
                break
            if cmd_token and cmd_token not in self.allowed_commands:
                violations.append(f"Command '{cmd_token}' is not in strict_allowlist.")
        return violations

    async def validate_and_run(
        self,
        command: str,
        *,
        stdin_text: str = "",
        dry_run: bool = False,
        allow_warnings: bool = False,
    ) -> DebugReport:
        warnings = self.inspect_safety(command)
        stages = self.split_pipeline(command)
        sandbox_violations = self.inspect_sandbox(stages)

        # Step 1: Non-executing bash syntax validation (bash -n)
        syntax_check = await self.bridge.execute(command, dry_run=True)
        if syntax_check.exit_code != 0:
            return DebugReport(
                command=command,
                syntax_valid=False,
                safety_warnings=warnings,
                pipeline_stages=stages,
                execution=syntax_check,
                model_feedback_prompt=self.build_model_diagnostic(command, syntax_check),
                sandbox_mode=self.sandbox_mode,
                sandbox_violations=sandbox_violations,
                blocked=False,
            )

        if dry_run:
            return DebugReport(
                command=command,
                syntax_valid=True,
                safety_warnings=warnings,
                pipeline_stages=stages,
                execution=syntax_check,
                model_feedback_prompt=None,
                sandbox_mode=self.sandbox_mode,
                sandbox_violations=sandbox_violations,
                blocked=False,
            )

        should_block = bool(sandbox_violations) or (
            bool(warnings) and self.sandbox_mode != "unrestricted" and not allow_warnings
        )
        if should_block:
            return DebugReport(
                command=command,
                syntax_valid=True,
                safety_warnings=warnings,
                pipeline_stages=stages,
                execution=None,
                model_feedback_prompt=None,
                sandbox_mode=self.sandbox_mode,
                sandbox_violations=sandbox_violations,
                blocked=True,
            )

        # Step 2: Live execution over separated stdin/stdout/stderr
        result = await self.bridge.execute(command, stdin_text=stdin_text, dry_run=False)
        feedback = self.build_model_diagnostic(command, result) if result.exit_code != 0 else None
        return DebugReport(
            command=command,
            syntax_valid=True,
            safety_warnings=warnings,
            pipeline_stages=stages,
            execution=result,
            model_feedback_prompt=feedback,
            sandbox_mode=self.sandbox_mode,
            sandbox_violations=sandbox_violations,
            blocked=False,
        )

    @staticmethod
    def build_model_diagnostic(command: str, result: ExecutionResult) -> str:
        return (
            "Diagnose and repair the following failed bash command:\n"
            f"Command: {command}\n"
            f"Exit Code: {result.exit_code}\n"
            f"STDERR:\n{result.stderr.strip() or '(empty)'}\n"
            f"STDOUT:\n{result.stdout.strip() or '(empty)'}"
        )
