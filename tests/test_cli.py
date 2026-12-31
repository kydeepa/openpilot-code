"""CLI tests via Typer's CliRunner. Ollama is replaced with a fake provider."""

from __future__ import annotations

import os
from pathlib import Path

from conftest import ScriptedProvider
from typer.testing import CliRunner

from local_agent.cli import main as cli_main
from local_agent.cli.main import _normalize_argv, app
from local_agent.config.settings import AgentConfig, load_config, save_config
from local_agent.store.db import Store

runner = CliRunner()


class FakeOllama:
    """Provider double for CLI tests that call health and model listing."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = False

    async def check_health(self):
        return True, "Ollama 0.40.0 is running"

    async def list_models(self):
        return [{"name": "qwen2.5:3b", "model": "qwen2.5:3b", "size_bytes": 0}]

    async def close(self):
        self.closed = True


def test_version_command_and_flag():
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert "0.1.0" in result.output
    flag = runner.invoke(app, ["--version"])
    assert flag.exit_code == 0
    assert "0.1.0" in flag.output


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in ("init", "doctor", "models", "status", "history", "config", "run"):
        assert name in result.output


def test_normalize_argv():
    assert _normalize_argv(["fix", "the", "bug"]) == ["run", "fix", "the", "bug"]
    assert _normalize_argv(["init"]) == ["init"]
    assert _normalize_argv(["--version"]) == ["--version"]
    assert _normalize_argv([]) == []


def test_init_writes_config(workspace: Path):
    result = runner.invoke(app, ["init", "--model", "demo-model", "--workspace", str(workspace)])
    assert result.exit_code == 0, result.output
    assert "Wrote config" in result.output
    cfg = load_config()
    assert cfg.model == "demo-model"
    assert cfg.workspace == str(workspace.resolve())

    again = runner.invoke(app, ["init", "--workspace", str(workspace)])
    assert again.exit_code == 0
    assert "already exists" in again.output


def test_config_set_and_show(workspace: Path):
    save_config(AgentConfig(workspace=str(workspace)))
    result = runner.invoke(app, ["config", "--set", "model=changed-model"])
    assert result.exit_code == 0, result.output
    assert load_config().model == "changed-model"

    bad = runner.invoke(app, ["config", "--set", "bogus=1"])
    assert bad.exit_code == 1
    assert "Unknown setting" in bad.output

    shell = runner.invoke(app, ["config", "--set", "allow_shell=true"])
    assert shell.exit_code == 1
    assert "Unknown setting" in shell.output

    shown = runner.invoke(app, ["config"])
    assert shown.exit_code == 0
    assert "changed-model" in shown.output


def test_status_and_history(workspace: Path):
    save_config(AgentConfig(workspace=str(workspace), model="status-model"))
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0, result.output
    assert "Local agent status" in result.output
    assert "status-model" in result.output
    hist = runner.invoke(app, ["history"])
    assert hist.exit_code == 0, hist.output
    assert "Sessions" in hist.output


def test_models_lists_available(workspace: Path, monkeypatch):
    save_config(AgentConfig(workspace=str(workspace)))
    monkeypatch.setattr(cli_main, "OllamaProvider", lambda **kwargs: FakeOllama(**kwargs))
    result = runner.invoke(app, ["models"])
    assert result.exit_code == 0, result.output
    assert "qwen2.5:3b" in result.output


def test_doctor_reports_ok(workspace: Path, monkeypatch):
    save_config(AgentConfig(workspace=str(workspace)))
    monkeypatch.setattr(cli_main, "OllamaProvider", lambda **kwargs: FakeOllama(**kwargs))
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "Python version is supported" in result.output
    assert "Model available" in result.output


def test_run_task_and_persist_history(workspace: Path, monkeypatch):
    save_config(AgentConfig(workspace=str(workspace), model="test-model"))
    monkeypatch.setattr(
        cli_main,
        "OllamaProvider",
        lambda **kwargs: ScriptedProvider(["All done."]),
    )
    result = runner.invoke(app, ["run", "--yes", "say", "hello"])
    assert result.exit_code == 0, result.output
    assert "Run report" in result.output
    assert "say hello" in result.output
    assert "completed" in result.output

    store = Store(Path(os.environ["LOCAL_AGENT_DATA_DIR"]) / "agent.sqlite3")
    tasks = store.list_tasks()
    assert len(tasks) == 1
    assert tasks[0].prompt == "say hello"
    assert tasks[0].status == "completed"
    assert tasks[0].finished_at is not None


def test_bare_task_is_treated_as_run(workspace: Path, monkeypatch):
    import sys

    import pytest

    save_config(AgentConfig(workspace=str(workspace), model="test-model"))
    monkeypatch.setattr(
        cli_main,
        "OllamaProvider",
        lambda **kwargs: ScriptedProvider(["Nothing to do."]),
    )
    monkeypatch.setattr(sys, "argv", ["local-agent", "please", "answer"])
    with pytest.raises(SystemExit) as exc:
        cli_main.main()
    assert exc.value.code == 0
    store = Store(Path(os.environ["LOCAL_AGENT_DATA_DIR"]) / "agent.sqlite3")
    tasks = store.list_tasks()
    assert tasks and tasks[0].prompt == "please answer"


def test_rollback_command_lists_and_restores(workspace: Path):
    save_config(AgentConfig(workspace=str(workspace), model="test-model"))
    store = Store(Path(os.environ["LOCAL_AGENT_DATA_DIR"]) / "agent.sqlite3")
    original = (workspace / "app.py").read_text(encoding="utf-8")
    store.save_backup(str(workspace), "app.py", original)
    (workspace / "app.py").write_text("broken = True\n", encoding="utf-8")

    listed = runner.invoke(app, ["rollback", "--list"])
    assert listed.exit_code == 0, listed.output
    assert "app.py" in listed.output

    restored = runner.invoke(app, ["rollback", "app.py", "--yes"])
    assert restored.exit_code == 0, restored.output
    assert (workspace / "app.py").read_text(encoding="utf-8") == original

    missing = runner.invoke(app, ["rollback", "missing.py", "--yes"])
    assert missing.exit_code == 1


def test_run_reports_provider_error(workspace: Path, monkeypatch, config):
    save_config(AgentConfig(workspace=str(workspace), model="test-model"))

    class BrokenProvider:
        def __init__(self, **kwargs):
            pass

        async def stream_chat(self, messages, *, model, **kwargs):
            from local_agent.models.base import StreamChunk

            yield StreamChunk(error="model is not installed")

        async def close(self):
            pass

    monkeypatch.setattr(cli_main, "OllamaProvider", BrokenProvider)
    result = runner.invoke(app, ["run", "--yes", "do it"])
    assert result.exit_code == 1
    assert "error" in result.output.lower()
