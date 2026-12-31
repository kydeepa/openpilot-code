"""Config loading, saving and environment overrides."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_agent.config.settings import (
    AgentConfig,
    default_store_path,
    load_config,
    save_config,
)


def test_defaults_when_file_missing(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.model == "qwen2.5:3b"
    assert cfg.ollama_host == "http://127.0.0.1:11434"
    assert cfg.permissions.write_requires_approval is True
    assert cfg.permissions.execute_requires_approval is True


def test_save_and_load_roundtrip(tmp_path: Path, workspace: Path):
    cfg = AgentConfig(
        model="my-model",
        workspace=str(workspace),
        max_iterations=4,
        permissions={"write_requires_approval": True},
    )
    target = tmp_path / "config.toml"
    written = save_config(cfg, target)
    assert written == target
    assert target.exists()
    loaded = load_config(target)
    assert loaded.model == "my-model"
    assert loaded.max_iterations == 4
    assert loaded.workspace == str(workspace.resolve())
    assert loaded.permissions.write_requires_approval is True


def test_env_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LOCAL_AGENT_MODEL", "env-model")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9999")
    monkeypatch.setenv("LOCAL_AGENT_MAX_ITERATIONS", "3")
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.model == "env-model"
    assert cfg.ollama_host == "http://127.0.0.1:9999"
    assert cfg.max_iterations == 3


def test_invalid_env_int_fails_loudly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LOCAL_AGENT_MAX_ITERATIONS", "many")
    with pytest.raises(ValueError, match="must be an integer"):
        load_config(tmp_path / "missing.toml")


def test_missing_workspace_raises(tmp_path: Path):
    cfg = AgentConfig(workspace=str(tmp_path / "does-not-exist"))
    target = tmp_path / "bad.toml"
    save_config(cfg, target)
    with pytest.raises(ValueError, match="Workspace does not exist"):
        load_config(target)


def test_data_dir_uses_override(workspace: Path):
    path = default_store_path()
    assert path.name == "agent.sqlite3"
    assert path.parent.name == "data"
