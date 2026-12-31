"""run_tests: detection, execution, summaries and failure analysis."""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from local_agent.security.policy import PolicyDecision
from local_agent.tools.base import Tool
from local_agent.types import ToolCallStatus, ToolResult
from local_agent.utils.process import read_capped_output
from local_agent.utils.text import truncate

PASS_RE = re.compile(r"(\d+) passed")

FAIL_RE = re.compile(r"(\d+) failed")

ERROR_RE = re.compile(r"(\d+) error")

SKIP_RE = re.compile(r"(\d+) skipped")

XFAIL_RE = re.compile(r"(\d+) xfailed")

FAIL_LINE_RE = re.compile(r"^(FAILED|ERROR) (.+?)(?: - .*)?$", re.MULTILINE)

ERROR_TYPE_RE = re.compile(r"^(\w+(?:\.\w+)*(?:Error|Exception|Failure)): (.+)$", re.MULTILINE)


@dataclass
class TestPlan:
    command: list[str]

    framework: str

    reason: str


def detect_tests(workspace: Path) -> TestPlan | None:
    """Find a likely test command. Returns None when nothing is found."""

    if (workspace / "package.json").exists():
        return TestPlan(["npm", "test"], "npm", "package.json found")

    for name in (
        "pytest.ini",
        "tox.ini",
        "pyproject.toml",
        "setup.cfg",
        "requirements.txt",
        "requirements-dev.txt",
    ):
        if (workspace / name).exists():
            return TestPlan([sys.executable, "-m", "pytest"], "pytest", f"{name} found")

    for directory in ("tests", "test"):
        if (workspace / directory).is_dir():
            return TestPlan(
                [sys.executable, "-m", "pytest"], "pytest", f"found {directory}/ directory"
            )

    if any(workspace.glob("test_*.py")) or any(workspace.glob("*_test.py")):
        return TestPlan([sys.executable, "-m", "pytest"], "pytest", "found test_*.py files")

    return None


class RunTestsTool(Tool):
    name = "run_tests"

    description = (
        "Run the project's tests with pytest or npm test. Requires approval. "
        "Returns a real summary and, on failure, the failing test names."
    )

    permission = "execute"

    input_schema = {
        "type": "object",
        "properties": {
            "args": {
                "type": "array",
                "items": {"type": "string"},
                "default": [],
                "description": "Extra pytest arguments such as ['-q'].",
            },
            "target": {
                "type": "string",
                "default": "",
                "description": "Optional file or directory to test.",
            },
            "framework": {
                "type": "string",
                "default": "",
                "description": "Force pytest or npm.",
            },
        },
        "required": [],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:

        extra = args.get("args") or []

        if not isinstance(extra, list) or not all(isinstance(a, str) for a in extra):
            raise ValueError("args must be a list of strings")

        args["args"] = extra[:100]

        target = args.get("target") or ""

        if not isinstance(target, str):
            raise ValueError("target must be a string")

        args["target"] = target

        framework = args.get("framework") or ""

        if not isinstance(framework, str):
            raise ValueError("framework must be a string")

        args["framework"] = framework

        return args

    def check(self, args: dict[str, Any]) -> PolicyDecision:

        return self.context.policy.check_command("run_tests", self.plan(args).command)

    def plan(self, args: dict[str, Any]) -> TestPlan:

        framework = (args.get("framework") or self.context.testing_framework or "").lower()

        if framework == "npm":
            return TestPlan(["npm", "test", *args["args"]], "npm", "forced npm")

        if framework == "pytest":
            return TestPlan(self._pytest_command(args), "pytest", "forced pytest")

        detected = detect_tests(self.context.workspace)

        if detected is None:
            return TestPlan(
                [sys.executable, "-m", "pytest"],
                "pytest",
                "no test files or config found; defaulting to pytest (it may report no tests)",
            )

        if detected.framework == "pytest":
            return TestPlan(
                self._pytest_command(args, base=detected.command),
                "pytest",
                detected.reason,
            )

        return detected

    def _pytest_command(self, args: dict[str, Any], base: list[str] | None = None) -> list[str]:

        command = list(base or [sys.executable, "-m", "pytest"])

        if args.get("target"):
            command.append(args["target"])

        command.extend(self.context.testing_args or [])
        command.extend(args.get("args") or [])

        if not any(a in ("-q", "-v") for a in command):
            command.append("-q")

        return command

    async def execute(self, args: dict[str, Any]) -> ToolResult:

        plan = self.plan(args)

        started = time.monotonic()

        env = os.environ.copy()

        env.setdefault("PYTHONIOENCODING", "utf-8")

        env.setdefault("PYTHONUTF8", "1")

        try:
            process = await asyncio.create_subprocess_exec(
                *plan.command,
                cwd=str(self.context.workspace),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
                shell=False,
            )

        except OSError as exc:
            return ToolResult(status=ToolCallStatus.FAILED, error=f"Cannot start tests: {exc}")

        try:
            stdout, truncated = await asyncio.wait_for(
                read_capped_output(process.stdout, self.context.max_command_output_chars * 12),
                timeout=self.context.testing_timeout,
            )
            await asyncio.wait_for(process.wait(), timeout=self.context.testing_timeout)

        except TimeoutError:
            process.kill()

            await process.wait()

            return ToolResult(
                status=ToolCallStatus.TIMEOUT,
                output=f"Tests timed out after {self.context.testing_timeout:.0f}s and were killed.",
                error="timeout",
            )

        except asyncio.CancelledError:
            process.kill()

            await process.wait()

            return ToolResult(
                status=ToolCallStatus.CANCELLED,
                output="Test run cancelled.",
                error="cancelled",
            )

        elapsed = int((time.monotonic() - started) * 1000)

        raw = (stdout or b"").decode("utf-8", errors="replace")

        summary = summarize_tests(raw)

        output = (
            f"$ {' '.join(plan.command)}\n"
            f"(cwd: {self.context.workspace}, exit code: {process.returncode}, {elapsed} ms)\n"
            f"{raw}"
        )

        output, _ = truncate(output, self.context.max_command_output_chars * 3)
        if truncated:
            output += "\n... [earlier test output truncated]"

        ok = process.returncode == 0

        data = {
            "framework": plan.framework,
            "reason": plan.reason,
            "command": plan.command,
            "exit_code": process.returncode,
            "duration_ms": elapsed,
            "summary": summary,
            "analysis": analyze_failure(raw, summary),
        }

        status = ToolCallStatus.SUCCEEDED if ok else ToolCallStatus.FAILED

        note = None

        if process.returncode == 5:
            # pytest exit code 5 means no tests were collected.

            status = ToolCallStatus.FAILED

            summary["note"] = "pytest found no tests to run (exit code 5)"

            note = "pytest found no tests to run (exit code 5)"

        elif not ok:
            note = f"{summary['failed']} failed, {summary['error']} errors"

        return ToolResult(status=status, output=output, data=data, error=note)


def summarize_tests(output: str) -> dict[str, Any]:
    """Turn pytest/npm text into counts and failing test names."""

    counts: dict[str, int] = {
        "passed": 0,
        "failed": 0,
        "error": 0,
        "skipped": 0,
        "xfailed": 0,
    }

    for pattern, key in (
        (PASS_RE, "passed"),
        (FAIL_RE, "failed"),
        (ERROR_RE, "error"),
        (SKIP_RE, "skipped"),
        (XFAIL_RE, "xfailed"),
    ):
        match = pattern.search(output)

        if match:
            counts[key] = int(match.group(1))

    failures = [m.group(2) for m in FAIL_LINE_RE.finditer(output) if m.group(1) == "FAILED"]

    errors = [m.group(2) for m in FAIL_LINE_RE.finditer(output) if m.group(1) == "ERROR"]

    total = counts["passed"] + counts["failed"] + counts["error"]

    summary: dict[str, Any] = {
        **counts,
        "failures": failures[:20],
        "errors": errors[:20],
        "total": total,
        "ok": counts["failed"] == 0 and counts["error"] == 0 and total > 0,
    }

    if total == 0:
        summary["note"] = "No test results were parsed. Do not treat this as passing."

    return summary


def analyze_failure(output: str, summary: dict[str, Any]) -> str:
    """Give a short, factual diagnosis of a failing test run."""

    if summary["total"] == 0:
        return (
            "No tests ran. Nothing was verified. Check that test files exist, that "
            "dependencies are installed, and that the test command is correct."
        )

    lines = [
        f"Result: {summary['passed']} passed, {summary['failed']} failed, "
        f"{summary['error']} errors, {summary['skipped']} skipped."
    ]

    if summary["failures"]:
        lines.append("Failing tests:")

        lines.extend(f"  - {name}" for name in summary["failures"][:10])

    types: dict[str, int] = {}

    for exc_type, _message in ERROR_TYPE_RE.findall(output):
        types[exc_type] = types.get(exc_type, 0) + 1

    if types:
        common = max(types, key=types.get)

        lines.append(f"Most frequent error type: {common} ({types[common]} occurrence(s))")

    if summary["failed"] or summary["error"]:
        lines.append(
            "Next step: read the traceback above the first FAILED line, fix the code or the "
            "test, then run run_tests again. This agent reports success only after a passing run."
        )

    return "\n".join(lines)
