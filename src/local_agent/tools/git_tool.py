"""git_status, git_diff and git_branch_info (all read-only)."""

from __future__ import annotations

import asyncio
import shutil
import time
from typing import Any

from local_agent.security.policy import PolicyDecision
from local_agent.tools.base import Tool
from local_agent.types import ToolCallStatus, ToolResult
from local_agent.utils.process import read_capped_output
from local_agent.utils.text import truncate

READ_ONLY_GIT_SUBCOMMANDS = {
    "status",
    "diff",
    "log",
    "show",
    "branch",
    "rev-parse",
    "remote",
    "tag",
    "stash",
    "ls-files",
    "describe",
    "blame",
    "shortlog",
    "count-objects",
}


def _git_available() -> bool:
    return shutil.which("git") is not None


async def _run_git(workspace: Any, args: list[str], timeout: float = 30.0) -> tuple[int, str]:
    try:
        process = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=str(workspace),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            shell=False,
        )
    except (FileNotFoundError, OSError) as exc:
        return 127, f"git could not be started: {exc}"
    try:
        stdout, was_truncated = await asyncio.wait_for(
            read_capped_output(process.stdout, 240_000), timeout=timeout
        )
        await asyncio.wait_for(process.wait(), timeout=timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        return 124, "git command timed out"
    output = (stdout or b"").decode("utf-8", errors="replace")
    if was_truncated:
        output = "... [earlier git output truncated]\n" + output
    return process.returncode or 0, output


def _is_repo(workspace: Any) -> bool:
    import subprocess

    try:
        result = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode == 0 and result.stdout.strip() == "true"
    except (OSError, subprocess.SubprocessError):
        return False


class GitStatusTool(Tool):
    name = "git_status"
    description = (
        "Show git status: branch, clean/dirty state, staged and unstaged files, "
        "and untracked files. Read-only."
    )
    permission = "read"
    input_schema = {
        "type": "object",
        "properties": {
            "short": {
                "type": "boolean",
                "default": True,
                "description": "Use short status format.",
            },
        },
        "required": [],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        if "short" not in args:
            args["short"] = True
        elif not isinstance(args["short"], bool):
            raise ValueError("short must be a boolean")
        return args

    def check(self, args: dict[str, Any]) -> PolicyDecision:
        if not _git_available():
            return PolicyDecision(False, "git is not installed or not on PATH")
        if not _is_repo(self.context.workspace):
            return PolicyDecision(False, "workspace is not a git repository")
        return self.context.policy.check_git("git_status", ["git", "status"])

    async def execute(self, args: dict[str, Any]) -> ToolResult:
        started = time.monotonic()
        code, output = await _run_git(
            self.context.workspace,
            ["status", "--porcelain=v1" if args["short"] else "status"],
        )
        elapsed = int((time.monotonic() - started) * 1000)
        if code != 0:
            return ToolResult(
                status=ToolCallStatus.FAILED, output=output[:4000], error=output[:500]
            )
        branch = await _branch(self.context.workspace)
        lines = [
            f"Branch: {branch}",
            f"Repository: {self.context.workspace}",
            f"Command: git status (exit {code}, {elapsed} ms)",
            "",
            output.strip() or "Working tree clean",
        ]
        return self.ok("\n".join(lines), {"branch": branch, "exit_code": code})


async def _branch(workspace: Any) -> str:
    code, out = await _run_git(workspace, ["rev-parse", "--abbrev-ref", "HEAD"])
    if code != 0:
        return "unknown"
    name = out.strip()
    if name == "HEAD":
        # Detached head: show the short commit instead.
        code2, out2 = await _run_git(workspace, ["rev-parse", "--short", "HEAD"])
        return f"detached at {out2.strip()}" if code2 == 0 else "detached"
    return name


class GitDiffTool(Tool):
    name = "git_diff"
    description = (
        "Show unstaged and staged git diffs, optionally for one file or a range. "
        "Read-only. Output is capped."
    )
    permission = "read"
    input_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "default": "",
                "description": "Optional file path to limit the diff.",
            },
            "staged": {
                "type": "boolean",
                "default": False,
                "description": "Show the staged diff instead.",
            },
            "stat": {
                "type": "boolean",
                "default": False,
                "description": "Show only the diffstat.",
            },
        },
        "required": [],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        if "staged" not in args:
            args["staged"] = False
        elif not isinstance(args["staged"], bool):
            raise ValueError("staged must be a boolean")
        if "stat" not in args:
            args["stat"] = False
        elif not isinstance(args["stat"], bool):
            raise ValueError("stat must be a boolean")
        path = args.get("path") or ""
        if not isinstance(path, str):
            raise ValueError("path must be a string")
        args["path"] = path
        return args

    def check(self, args: dict[str, Any]) -> PolicyDecision:
        if not _git_available():
            return PolicyDecision(False, "git is not installed or not on PATH")
        if not _is_repo(self.context.workspace):
            return PolicyDecision(False, "workspace is not a git repository")
        if args["path"]:
            try:
                self.context.policy.resolve(self.context.workspace, args["path"])
            except Exception as exc:
                return PolicyDecision(False, str(exc))
        return self.context.policy.check_git("git_diff", ["git", "diff"])

    async def execute(self, args: dict[str, Any]) -> ToolResult:
        started = time.monotonic()
        cmd = ["diff"]
        if args["staged"]:
            cmd.append("--staged")
        if args["stat"]:
            cmd.append("--stat")
        else:
            cmd.append("--no-color")
        if args["path"]:
            cmd.append("--")
            cmd.append(args["path"])
        code, output = await _run_git(self.context.workspace, cmd)
        elapsed = int((time.monotonic() - started) * 1000)
        if code != 0:
            return ToolResult(
                status=ToolCallStatus.FAILED, output=output[:4000], error=output[:500]
            )
        label = "staged" if args["staged"] else "unstaged"
        if args["stat"]:
            title = f"Diffstat ({label})"
        elif args["path"]:
            title = f"Diff for {args['path']} ({label})"
        else:
            title = f"Diff ({label})"
        text = output.strip() or "(no changes)"
        if not args["stat"]:
            text, _ = truncate(text, 60_000)
        header = f"{title}\nCommand: git {' '.join(cmd)} (exit {code}, {elapsed} ms)\n\n"
        return self.ok(header + text, {"exit_code": code, "bytes": len(text)})
