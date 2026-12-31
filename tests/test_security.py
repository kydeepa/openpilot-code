"""Policy engine: traversal, sensitive files, commands, approvals, audit."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_agent.security.exceptions import WorkspaceError
from local_agent.security.policy import PolicyEngine, is_sensitive_path
from local_agent.types import PermissionLevel
from local_agent.utils.paths import resolve_inside


def test_resolve_inside_rejects_traversal(workspace: Path, tmp_path: Path):
    assert resolve_inside(workspace, "app.py") == (workspace / "app.py").resolve()
    with pytest.raises(WorkspaceError):
        resolve_inside(workspace, "../outside.txt")
    with pytest.raises(WorkspaceError):
        resolve_inside(workspace, str(tmp_path / "outside.txt"))


def test_sensitive_paths(workspace: Path):
    assert is_sensitive_path(workspace / ".env") is True
    assert is_sensitive_path(workspace / ".ssh") is True
    assert is_sensitive_path(workspace / ".aws" / "config") is True
    assert is_sensitive_path(workspace / "app.py") is False


def test_policy_read_rules(policy: PolicyEngine):
    assert policy.check_read("read_file", "app.py").allowed is True
    assert policy.check_read("read_file", ".env").allowed is False
    assert policy.check_read("read_file", "../secrets.txt").allowed is False
    assert policy.check_read("read_file", "node_modules/lib.js").allowed is False


def test_policy_write_requires_approval(workspace: Path):
    calls: list[tuple[str, str]] = []

    def approve(tool: str, detail: str) -> bool:
        calls.append((tool, detail))
        return True

    policy = PolicyEngine(
        workspace=workspace, write_requires_approval=True, approval_callback=approve
    )
    decision = policy.check_write("write_file", "new.py")
    assert decision.allowed is True
    assert decision.level is PermissionLevel.EDIT
    assert calls and calls[0][0] == "write_file"

    deny = PolicyEngine(
        workspace=workspace,
        write_requires_approval=True,
        approval_callback=lambda tool, detail: False,
    )
    assert deny.check_write("write_file", "new.py").allowed is False


def test_policy_write_blocks_sensitive_and_escape(policy: PolicyEngine):
    assert policy.check_write("write_file", ".env").allowed is False
    assert policy.check_write("write_file", "../outside.py").allowed is False
    assert policy.check_write("write_file", "missing_dir/file.py").allowed is False


def test_policy_commands(workspace: Path):
    blocked = PolicyEngine(workspace=workspace, execute_requires_approval=False)
    assert blocked.check_command("run_command", ["rm", "-rf", "."]).allowed is False
    assert blocked.check_command("run_command", ["git", "push"]).allowed is False
    assert blocked.check_command("run_command", ["sudo", "ls"]).allowed is False
    assert blocked.check_command("run_command", ["cmd.exe", "/c", "echo hi"]).allowed is False
    assert (
        blocked.check_command("run_command", ["powershell", "-Command", "Get-ChildItem"]).allowed
        is False
    )
    assert blocked.check_command("run_command", ["bash", "-c", "echo hi"]).allowed is False
    assert blocked.check_command("run_command", ["python", "-c", "x"], shell=True).allowed is False
    allowed = blocked.check_command("run_command", ["python", "--version"])
    assert allowed.allowed is True
    assert allowed.level is PermissionLevel.EXECUTE

    denied = PolicyEngine(
        workspace=workspace,
        execute_requires_approval=True,
        approval_callback=lambda tool, detail: False,
    )
    assert denied.check_command("run_command", ["python", "--version"]).allowed is False


def test_policy_git_rules(workspace: Path):
    policy = PolicyEngine(workspace=workspace, execute_requires_approval=False)
    assert policy.check_git("git_status", ["git", "status"]).allowed is True
    assert policy.check_git("git_tool", ["git", "commit"]).allowed is False
    assert policy.check_git("git_tool", ["git", "push"]).allowed is False


def test_policy_audit_records_denials(workspace: Path):
    policy = PolicyEngine(workspace=workspace)
    before = len(policy.audit)
    policy.record("read_file", "read", allowed=False, reason="nope")
    assert len(policy.audit) == before + 1
    assert policy.denied_count == 1
    entry = policy.audit[-1]
    assert entry.tool == "read_file"
    assert entry.allowed is False
    assert entry.reason == "nope"
