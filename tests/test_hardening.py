"""Security hardening: symlinks, secret redaction, backups, limits."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from conftest import run_async

from local_agent.agents.loop import AgentLoop, trim_history
from local_agent.security.exceptions import WorkspaceError
from local_agent.security.policy import PolicyEngine, is_sensitive_path
from local_agent.store.backups import restore_backup
from local_agent.store.db import Store
from local_agent.tools.registry import ToolRegistry
from local_agent.types import PermissionLevel, ToolCallStatus
from local_agent.utils.paths import resolve_inside
from local_agent.utils.text import redact_secrets, truncate


def _make_symlink(target: Path, link: Path) -> bool:
    try:
        link.symlink_to(target)
        return True
    except (OSError, NotImplementedError):
        return False


def test_symlink_escape_is_blocked(workspace: Path, tmp_path: Path):
    outside = tmp_path / "outside.txt"
    outside.write_text("top secret\n", encoding="utf-8")
    link = workspace / "link.txt"
    if not _make_symlink(outside, link):
        pytest.skip("symlinks are not permitted on this system")
    with pytest.raises(WorkspaceError):
        resolve_inside(workspace, "link.txt")
    policy = PolicyEngine(workspace=workspace, write_requires_approval=False)
    assert policy.check_read("read_file", "link.txt").allowed is False
    assert policy.check_write("write_file", "link.txt").allowed is False


def test_symlink_directory_escape_is_blocked(workspace: Path, tmp_path: Path):
    outside = tmp_path / "outside-dir"
    outside.mkdir()
    (outside / "data.py").write_text("x = 1\n", encoding="utf-8")
    link = workspace / "linked"
    if not _make_symlink(outside, link):
        pytest.skip("symlinks are not permitted on this system")
    with pytest.raises(WorkspaceError):
        resolve_inside(workspace, "linked/data.py")


def test_sensitive_path_patterns():
    assert is_sensitive_path(".env.production.local") is True
    assert is_sensitive_path("config/secrets.yaml") is True
    assert is_sensitive_path("api_token.json") is True
    assert is_sensitive_path("server.pem") is True
    assert is_sensitive_path("token.py") is False
    assert is_sensitive_path("app.py") is False


def test_program_path_is_normalized_in_policy(workspace: Path):
    policy = PolicyEngine(workspace=workspace, execute_requires_approval=False)
    assert policy.check_command("run_command", ["/usr/bin/rm", "-rf", "."]).allowed is False
    assert policy.check_command("run_command", ["C:/tools/sudo.exe", "ls"]).allowed is False
    assert policy.check_command("run_command", ["python", "x.py"]).allowed is True


def test_allowed_and_denied_command_lists(workspace: Path):
    deny = PolicyEngine(
        workspace=workspace,
        execute_requires_approval=False,
        denied_commands=["pytest"],
    )
    assert deny.check_command("run_command", ["pytest", "-q"]).allowed is False

    allow = PolicyEngine(
        workspace=workspace,
        execute_requires_approval=False,
        allowed_commands=["python"],
    )
    assert allow.check_command("run_command", ["python", "x.py"]).allowed is True
    assert allow.check_command("run_command", ["npm", "test"]).allowed is False


def test_command_arguments_are_refused_on_shell_patterns(workspace: Path):
    policy = PolicyEngine(workspace=workspace, execute_requires_approval=False)
    assert policy.check_command("run_command", ["echo", "x", "|", "sh"]).allowed is False
    assert policy.check_command("run_command", []).allowed is False
    assert policy.check_command("run_command", ["-x"]).allowed is False


def test_git_writes_are_refused(workspace: Path):
    policy = PolicyEngine(workspace=workspace, execute_requires_approval=False)
    for argv in (
        ["git", "commit", "-m", "x"],
        ["git", "push"],
        ["git", "reset", "--hard"],
        ["git", "branch", "-D", "main"],
        ["git", "stash", "clear"],
    ):
        assert policy.check_git("git_tool", argv).allowed is False


def test_redact_secrets():
    assert redact_secrets("key=sk-abcdefghijklmnopqrstuvwx") == "key=[REDACTED_KEY]"
    assert "ghp_" not in redact_secrets("token ghp_" + "a" * 30)
    text = "password=hunter2 api_key: 'abcd1234'"
    redacted = redact_secrets(text)
    assert "hunter2" not in redacted
    assert "abcd1234" not in redacted
    assert redact_secrets("plain text") == "plain text"


def test_audit_rows_are_redacted(tmp_path: Path, workspace: Path):
    store = Store(tmp_path / "agent.sqlite3")
    store.add_audit(
        str(workspace),
        "run_command",
        "run",
        True,
        "password=hunter2",
        "path",
        "execute",
    )
    row = store.audit_rows(limit=1)[0]
    assert "hunter2" not in row.reason
    policy = PolicyEngine(workspace=workspace)
    policy.record("x", "y", False, reason="secret=topsecret")
    assert "topsecret" not in policy.audit[-1].reason


def test_backup_and_restore(tmp_path: Path, workspace: Path, make_context):
    store = Store(tmp_path / "agent.sqlite3")
    registry = ToolRegistry(make_context(store=store))
    original = (workspace / "app.py").read_text(encoding="utf-8")

    result = run_async(
        registry.get("write_file").run(
            {
                "path": "app.py",
                "content": "def add(a, b):\n    return a + b + 0\n",
                "overwrite": True,
            }
        )
    )
    assert result.status is ToolCallStatus.SUCCEEDED
    created = run_async(
        registry.get("write_file").run({"path": "new_file.py", "content": "x = 1\n"})
    )
    assert created.status is ToolCallStatus.SUCCEEDED

    backups = store.list_backups(str(workspace))
    assert {record.path for record in backups} == {"app.py", "new_file.py"}

    message = restore_backup(store, workspace, "app.py")
    assert "Restored app.py" in message
    assert (workspace / "app.py").read_text(encoding="utf-8") == original

    message = restore_backup(store, workspace, "new_file.py")
    assert "Removed new_file.py" in message
    assert not (workspace / "new_file.py").exists()

    with pytest.raises(ValueError, match="No backup"):
        restore_backup(store, workspace, "README.md")
    with pytest.raises(WorkspaceError):
        restore_backup(store, workspace, "../outside.py")


def test_patch_creates_backups_for_every_file(tmp_path: Path, workspace: Path, make_context):
    store = Store(tmp_path / "agent.sqlite3")
    registry = ToolRegistry(make_context(store=store))
    patch = (
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a, b):\n"
        "-    return a + b\n"
        "+    return a + b + 0\n"
        "--- a/README.md\n"
        "+++ b/README.md\n"
        "@@ -1,1 +1,1 @@\n"
        "-# Demo\n"
        "+# Demo project\n"
    )
    result = run_async(registry.get("apply_patch").run({"patch": patch}))
    assert result.status is ToolCallStatus.SUCCEEDED, result.error
    assert "+    return a + b + 0" in result.data["diff"]
    backups = {record.path for record in store.list_backups(str(workspace))}
    assert {"app.py", "README.md"} <= backups


def test_audit_survives_missing_store(make_context, workspace: Path):
    context = make_context(store=None)
    registry = ToolRegistry(context)
    result = run_async(registry.get("read_file").run({"path": ".env"}))
    assert result.status is ToolCallStatus.DENIED
    assert context.policy.audit
    assert context.policy.denied_count >= 1


def test_trim_history_keeps_overview_and_newest():
    history = [{"role": "tool", "content": "Repository overview: " + "x" * 500}]
    for index in range(50):
        history.append({"role": "user", "content": f"message {index} " + "y" * 100})
    trimmed = trim_history(history, 1500)
    assert trimmed[0]["content"].startswith("Repository overview:")
    assert len(trimmed) < len(history)
    assert trimmed[-1]["content"].startswith("message 49")
    total = sum(len(item["content"]) for item in trimmed)
    assert total <= 1500 + 200


def test_loop_trims_context_between_turns(scripted_provider, config, registry, workspace: Path):
    (workspace / "big.txt").write_text("z" * 5000, encoding="utf-8")
    provider = scripted_provider(
        [
            {
                "content": "",
                "tool_calls": [{"name": "read_file", "arguments": {"path": "big.txt"}}],
            },
            "Done.",
        ]
    )
    small = config.model_copy(update={"max_context_chars": 2000})
    loop = AgentLoop(provider, registry, small, None, workspace)
    loop._tests_disabled = True
    result = run_async(loop.run("read the big file"))
    assert result.report.status == "completed"
    assert len(provider.calls) == 2
    second_call_chars = sum(len(message.content) for message in provider.calls[1])
    assert second_call_chars < 5000


def test_loop_streams_provider_tool_calls(scripted_provider, config, registry, workspace: Path):
    provider = scripted_provider(
        [
            {
                "content": "",
                "tool_calls": [{"name": "read_file", "arguments": {"path": "app.py"}}],
            },
            "All done.",
        ]
    )
    loop = AgentLoop(provider, registry, config, None, workspace)
    loop._tests_disabled = True
    result = run_async(loop.run("read app.py"))
    assert result.report.status == "completed"
    assert result.report.tool_calls == 1
    assert any(step.get("tool") == "read_file" for step in result.transcript)


def test_loop_reports_failing_tests_as_not_completed(
    scripted_provider, config, registry, workspace: Path
):
    (workspace / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (workspace / "tests" / "test_app.py").write_text(
        "from app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    provider = scripted_provider(
        [
            {
                "content": "",
                "tool_calls": [
                    {
                        "name": "write_file",
                        "arguments": {"path": "note.py", "content": "x = 1\n"},
                    }
                ],
            },
            "I changed one file.",
        ]
    )
    loop = AgentLoop(provider, registry, config, None, workspace)
    loop._tests_disabled = False
    result = run_async(loop.run("write note.py"))
    assert result.report.status == "tests_failed"
    assert result.report.test_summary is not None
    assert "failed" in result.report.test_summary


def test_rollback_only_touches_workspace(workspace: Path, tmp_path: Path):
    store = Store(tmp_path / "agent.sqlite3")
    with pytest.raises(ValueError):
        restore_backup(store, workspace, ".env")
    with pytest.raises(WorkspaceError):
        restore_backup(store, workspace, str(tmp_path / "elsewhere.txt"))


def test_levels_cover_four_values(levels):
    assert {level.value for level in levels} == {
        "read",
        "edit",
        "execute",
        "destructive",
    }
    assert PermissionLevel.parse("EDIT") is PermissionLevel.EDIT


def test_truncate_marks_cut():
    text, cut = truncate("a" * 1000, 100)
    assert cut is True
    assert len(text) <= 100
    assert "truncated" in text


def test_windows_reserved_cwd_escape_is_blocked(make_context, workspace: Path):
    policy = PolicyEngine(workspace=workspace, execute_requires_approval=False)
    context = make_context(policy=policy)
    registry = ToolRegistry(context)
    result = asyncio.run(
        registry.get("run_command").run({"command": "python", "args": ["-V"], "cwd": ".."})
    )
    assert result.status is ToolCallStatus.DENIED


def test_write_into_excluded_directory_is_blocked(make_context, workspace: Path):
    policy = PolicyEngine(workspace=workspace, write_requires_approval=False)
    registry = ToolRegistry(make_context(policy=policy))
    result = asyncio.run(
        registry.get("write_file").run({"path": "node_modules/evil.js", "content": "x\n"})
    )
    assert result.status is ToolCallStatus.DENIED
    assert not (workspace / "node_modules" / "evil.js").exists()


def test_environment_for_subprocess_has_utf8(make_context, registry, workspace: Path):
    # The test tool sets UTF-8 environment variables for the child process.
    import sys

    created = asyncio.run(
        registry.get("write_file").run(
            {
                "path": "echo_env.py",
                "content": "import os\nprint(os.environ.get('PYTHONIOENCODING'))\n",
            }
        )
    )
    assert created.status is ToolCallStatus.SUCCEEDED
    result = asyncio.run(
        registry.get("run_command").run({"command": sys.executable, "args": ["echo_env.py"]})
    )
    assert result.status is ToolCallStatus.SUCCEEDED
    assert "utf-8" in result.output.lower()
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")


def test_loop_retries_write_file_with_overwrite(
    scripted_provider, config, registry, workspace: Path
):
    import json

    new_content = "def add(a, b):\n    return a + b + 0\n"
    provider = scripted_provider(
        [
            json.dumps(
                {
                    "actions": [
                        {
                            "name": "write_file",
                            "arguments": {"path": "app.py", "content": new_content},
                        }
                    ]
                }
            ),
            "Updated app.py.",
        ]
    )
    loop = AgentLoop(provider, registry, config, None, workspace)
    loop._tests_disabled = True
    result = run_async(loop.run("edit app.py"))
    assert result.report.status == "completed"
    assert result.report.changes == ["app.py"]
    assert (workspace / "app.py").read_text(encoding="utf-8") == new_content
