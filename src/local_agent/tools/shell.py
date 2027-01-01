"""run_command: approval-gated, non-shell subprocess execution."""

from __future__ import annotations

import asyncio
import os
import shutil
import time
from typing import Any

from local_agent.security.policy import PolicyDecision
from local_agent.tools.base import Tool
from local_agent.types import ToolCallStatus, ToolResult
from local_agent.utils.process import read_capped_output
from local_agent.utils.text import truncate


class RunCommandTool(Tool):
    name = "run_command"
    description = (
        "Run a command in the workspace with an argument array, no shell by default. "
        "Requires approval. Timeouts and output limits apply. Never use shell "
        "operators such as | or >; use run_tests or a script file instead."
    )
    permission = "execute"
    input_schema = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "Command name, e.g. pytest or python.",
            },
            "args": {
                "type": "array",
                "items": {"type": "string"},
                "default": [],
                "description": "Arguments, no quoting or shell syntax.",
            },
            "cwd": {
                "type": "string",
                "default": ".",
                "description": "Working directory inside the workspace.",
            },
            "timeout_seconds": {
                "type": "number",
                "minimum": 1,
                "maximum": 600,
                "default": 120,
            },
            "shell": {
                "type": "boolean",
                "default": False,
                "description": "Must be false. Shell execution is blocked by policy.",
            },
        },
        "required": ["command"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        args["command"] = self.require_string(args, "command", max_length=200)
        raw_args = args.get("args")
        if raw_args is None:
            raw_args = []
        if not isinstance(raw_args, list) or not all(isinstance(a, str) for a in raw_args):
            raise ValueError("args must be a list of strings")
        if len(raw_args) > 200:
            raise ValueError("too many arguments (max 200)")
        args["args"] = raw_args
        if "cwd" not in args:
            args["cwd"] = "."
        if not isinstance(args["cwd"], str):
            raise ValueError("cwd must be a string")
        if "timeout_seconds" not in args:
            args["timeout_seconds"] = 120
        else:
            value = args["timeout_seconds"]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("timeout_seconds must be a number")
            args["timeout_seconds"] = float(value)
        if "shell" not in args:
            args["shell"] = False
        elif not isinstance(args["shell"], bool):
            raise ValueError("shell must be a boolean")
        return args

    def check(self, args: dict[str, Any]) -> PolicyDecision:
        argv = [args["command"], *args["args"]]
        if args["shell"]:
            return PolicyDecision(
                False,
                "shell mode is disabled; pass an argument list instead",
            )
        decision = self.context.policy.check_command("run_command", argv)
        if not decision.allowed:
            return decision
        try:
            cwd = self.context.policy.resolve(self.context.workspace, args["cwd"])
        except Exception as exc:
            return PolicyDecision(False, str(exc))
        if not cwd.is_dir():
            return PolicyDecision(False, f"working directory does not exist: {args['cwd']}")
        return decision

    async def execute(self, args: dict[str, Any]) -> ToolResult:
        argv = [args["command"], *args["args"]]
        if shutil.which(argv[0]) is None and _looks_like_path(argv[0]) is False:
            return ToolResult(
                status=ToolCallStatus.FAILED,
                error=f"Command not found: {argv[0]}",
            )
        cwd = self.context.policy.resolve(self.context.workspace, args["cwd"])
        timeout = min(float(args["timeout_seconds"]), self.context.max_command_seconds)
        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUNBUFFERED", "1")
        started = time.monotonic()
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
                shell=False,
            )
        except FileNotFoundError:
            return ToolResult(
                status=ToolCallStatus.FAILED,
                error=f"Command not found: {argv[0]}",
            )
        except OSError as exc:
            return ToolResult(status=ToolCallStatus.FAILED, error=f"Cannot start command: {exc}")
        try:
            stdout, truncated = await asyncio.wait_for(
                read_capped_output(process.stdout, self.context.max_command_output_chars * 4),
                timeout=timeout,
            )
            await asyncio.wait_for(process.wait(), timeout=timeout)
        except TimeoutError:
            process.kill()
            await process.wait()
            return ToolResult(
                status=ToolCallStatus.TIMEOUT,
                output=f"Command timed out after {timeout:.0f}s and was killed.",
                error=f"timeout after {timeout:.0f}s",
            )
        except asyncio.CancelledError:
            process.kill()
            await process.wait()
            return ToolResult(
                status=ToolCallStatus.CANCELLED,
                output="Command cancelled by the user.",
                error="cancelled",
            )
        elapsed = int((time.monotonic() - started) * 1000)
        text = (stdout or b"").decode("utf-8", errors="replace")
        output, char_truncated = truncate(text, self.context.max_command_output_chars)
        truncated = truncated or char_truncated
        if truncated:
            output += "\n... [output truncated]"
        header = f"$ {' '.join(argv)}\n(cwd: {args['cwd']}, exit code: {process.returncode}, {elapsed} ms)\n"
        ok = process.returncode == 0
        status = ToolCallStatus.SUCCEEDED if ok else ToolCallStatus.FAILED
        return ToolResult(
            status=status,
            output=header + output,
            data={
                "exit_code": process.returncode,
                "duration_ms": elapsed,
                "truncated": truncated,
                "command": argv,
            },
            error=None if ok else f"exit code {process.returncode}",
        )


def _looks_like_path(value: str) -> bool:
    return os.path.sep in value or (os.path.altsep and os.path.altsep in value)
