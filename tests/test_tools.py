"""Tool behaviour: reads, writes, patches, commands, tests."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from local_agent.security.policy import PolicyEngine
from local_agent.tools.registry import ToolRegistry
from local_agent.tools.tests_tool import analyze_failure, summarize_tests
from local_agent.types import ToolCallStatus


def run_tool(registry: ToolRegistry, name: str, args: dict):
    tool = registry.get(name)
    assert tool is not None
    return asyncio.run(tool.run(args))


def test_registry_exposes_nine_tools(registry: ToolRegistry):
    assert registry.names() == [
        "apply_patch",
        "git_diff",
        "git_status",
        "list_files",
        "read_file",
        "run_command",
        "run_tests",
        "search_code",
        "write_file",
    ]
    schemas = registry.schemas()
    assert len(schemas) == 9
    for schema in schemas:
        assert schema["type"] == "function"
        assert schema["function"]["name"] in registry.names()
        assert schema["function"]["parameters"]["type"] == "object"


def test_read_file_and_denials(registry: ToolRegistry, workspace: Path):
    result = run_tool(registry, "read_file", {"path": "app.py"})
    assert result.status is ToolCallStatus.SUCCEEDED
    assert "def add" in result.output

    denied = run_tool(registry, "read_file", {"path": ".env"})
    assert denied.status is ToolCallStatus.DENIED

    escape = run_tool(registry, "read_file", {"path": "../outside.txt"})
    assert escape.status is ToolCallStatus.DENIED


def test_list_files_and_search(registry: ToolRegistry):
    listed = run_tool(registry, "list_files", {"path": "."})
    assert listed.status is ToolCallStatus.SUCCEEDED
    assert "app.py" in listed.output
    assert "node_modules" not in listed.output

    found = run_tool(registry, "search_code", {"query": "def add"})
    assert found.status is ToolCallStatus.SUCCEEDED
    assert "app.py" in found.output


def test_list_files_refuses_sensitive_and_excluded_directories(registry, workspace: Path):
    (workspace / ".aws").mkdir()
    (workspace / ".aws" / "config").write_text("profile=private", encoding="utf-8")
    (workspace / ".git").mkdir()
    (workspace / ".git" / "config").write_text("private", encoding="utf-8")

    aws = run_tool(registry, "list_files", {"path": ".aws"})
    git = run_tool(registry, "list_files", {"path": ".git"})
    assert aws.status is ToolCallStatus.DENIED
    assert git.status is ToolCallStatus.DENIED


def test_search_code_respects_requested_directory(registry, workspace: Path):
    nested = workspace / "nested"
    nested.mkdir()
    (nested / "match.py").write_text("needle\n", encoding="utf-8")
    (workspace / "outside.py").write_text("needle\n", encoding="utf-8")

    result = run_tool(registry, "search_code", {"query": "needle", "path": "nested"})
    assert result.status is ToolCallStatus.SUCCEEDED
    assert "nested/match.py" in result.output
    assert "outside.py" not in result.output


def test_write_file_create_and_overwrite(registry: ToolRegistry, workspace: Path):
    created = run_tool(registry, "write_file", {"path": "new.py", "content": "x = 1\n"})
    assert created.status is ToolCallStatus.SUCCEEDED
    assert (workspace / "new.py").read_text(encoding="utf-8") == "x = 1\n"

    refused = run_tool(registry, "write_file", {"path": "new.py", "content": "x = 2\n"})
    assert refused.status is ToolCallStatus.DENIED

    updated = run_tool(
        registry,
        "write_file",
        {"path": "new.py", "content": "x = 2\n", "overwrite": True},
    )
    assert updated.status is ToolCallStatus.SUCCEEDED
    assert (workspace / "new.py").read_text(encoding="utf-8") == "x = 2\n"


def test_write_file_denied_without_approval(make_context, workspace: Path):
    policy = PolicyEngine(
        workspace=workspace,
        write_requires_approval=True,
        approval_callback=lambda tool, detail: False,
    )
    registry = ToolRegistry(make_context(policy=policy))
    result = run_tool(registry, "write_file", {"path": "blocked.py", "content": "x = 1\n"})
    assert result.status is ToolCallStatus.DENIED
    assert not (workspace / "blocked.py").exists()

    sensitive = run_tool(registry, "write_file", {"path": ".env", "content": "x"})
    assert sensitive.status is ToolCallStatus.DENIED
    escape = run_tool(registry, "write_file", {"path": "../escape.py", "content": "x"})
    assert escape.status is ToolCallStatus.DENIED


def test_schema_error_for_bad_args(registry: ToolRegistry):
    result = run_tool(registry, "read_file", {})
    assert result.status is ToolCallStatus.SCHEMA_ERROR


def test_apply_patch_roundtrip(registry: ToolRegistry, workspace: Path):
    patch = (
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a, b):\n"
        "-    return a + b\n"
        "+    return a + b + 0\n"
    )
    result = run_tool(registry, "apply_patch", {"patch": patch})
    assert result.status is ToolCallStatus.SUCCEEDED
    assert "a + b + 0" in (workspace / "app.py").read_text(encoding="utf-8")


def test_failed_patch_keeps_no_partial_writes(registry: ToolRegistry, workspace: Path):
    before = (workspace / "app.py").read_text(encoding="utf-8")
    patch = (
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a, b):\n"
        "-    return a + b\n"
        "+    return a + b + 1\n"
        "--- a/README.md\n"
        "+++ b/README.md\n"
        "@@ -1,1 +1,1 @@\n"
        "-# Nope\n"
        "+# Nope\n"
    )
    result = run_tool(registry, "apply_patch", {"patch": patch})
    assert result.status is ToolCallStatus.FAILED
    assert (workspace / "app.py").read_text(encoding="utf-8") == before


def test_run_command_success_and_failures(make_context, workspace: Path):
    registry = ToolRegistry(make_context(max_command_seconds=0.3))
    ok = run_tool(
        registry,
        "run_command",
        {"command": sys.executable, "args": ["-c", "print('hello')"]},
    )
    assert ok.status is ToolCallStatus.SUCCEEDED
    assert "hello" in ok.output

    missing = run_tool(registry, "run_command", {"command": "definitely-not-a-real-command-xyz"})
    assert missing.status is ToolCallStatus.FAILED
    assert "not found" in (missing.error or "").lower()

    blocked = run_tool(registry, "run_command", {"command": "rm", "args": ["-rf", "."]})
    assert blocked.status is ToolCallStatus.DENIED

    shell = run_tool(
        registry,
        "run_command",
        {"command": sys.executable, "args": ["-c", "print(1)"], "shell": True},
    )
    assert shell.status is ToolCallStatus.DENIED

    slow = run_tool(
        registry,
        "run_command",
        {
            "command": sys.executable,
            "args": ["-c", "import time; time.sleep(2)"],
            "timeout_seconds": 1,
        },
    )
    assert slow.status is ToolCallStatus.TIMEOUT


def test_run_command_normalizes_missing_executable_error(make_context, monkeypatch):
    monkeypatch.setattr(
        "local_agent.tools.shell.shutil.which",
        lambda _command: "resolved-but-missing-command",
    )
    registry = ToolRegistry(make_context())

    result = run_tool(
        registry,
        "run_command",
        {"command": "definitely-not-a-real-command-xyz"},
    )

    assert result.status is ToolCallStatus.FAILED
    assert result.error == "Command not found: definitely-not-a-real-command-xyz"


def test_run_command_caps_output_while_preserving_tail(make_context):
    registry = ToolRegistry(make_context(max_command_output_chars=1_000))
    result = run_tool(
        registry,
        "run_command",
        {
            "command": sys.executable,
            "args": ["-c", "print('x' * 200000); print('FINAL_MARKER')"],
        },
    )
    assert result.status is ToolCallStatus.SUCCEEDED
    assert result.data["truncated"] is True
    assert "FINAL_MARKER" in result.output
    assert len(result.output) < 2_000


def test_run_tests_real_pytest(registry: ToolRegistry):
    result = run_tool(registry, "run_tests", {"args": ["-q"], "target": ""})
    assert result.status is ToolCallStatus.SUCCEEDED, result.output
    summary = result.data["summary"]
    assert summary["passed"] >= 1
    assert summary["failed"] == 0
    assert summary["ok"] is True


def test_run_tests_plan_uses_configured_pytest_args(make_context):
    registry = ToolRegistry(make_context(testing_args=["-ra", "--strict-markers"]))
    tool = registry.get("run_tests")
    assert tool is not None
    plan = tool.plan({"args": [], "target": "", "framework": "pytest"})
    assert "-ra" in plan.command
    assert "--strict-markers" in plan.command


def test_summarize_tests():
    output = (
        "FAILED tests/test_x.py::test_bad - AssertionError: boom\n"
        "1 failed, 2 passed, 1 skipped in 0.12s\n"
    )
    summary = summarize_tests(output)
    assert summary["passed"] == 2
    assert summary["failed"] == 1
    assert summary["skipped"] == 1
    assert summary["failures"] == ["tests/test_x.py::test_bad"]
    assert summary["ok"] is False
    text = analyze_failure(output, summary)
    assert "test_bad" in text


def test_summarize_tests_no_results_is_not_passing():
    summary = summarize_tests("no tests ran")
    assert summary["total"] == 0
    assert summary["ok"] is False
    assert "not" in summary["note"].lower()
    assert "No tests ran" in analyze_failure("no tests ran", summary)
