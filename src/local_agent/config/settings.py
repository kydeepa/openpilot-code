"""Configuration loaded from files, environment and command line."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

APP_DIR_NAME = "local-agent"


class PermissionProfile(BaseModel):
    """Which permission levels require approval."""

    model_config = ConfigDict(extra="ignore")

    write_requires_approval: bool = True
    execute_requires_approval: bool = True
    destructive_requires_confirmation: bool = True
    allowed_commands: list[str] = Field(default_factory=list)
    denied_commands: list[str] = Field(default_factory=list)


class ToolSettings(BaseModel):
    """Per tool output limits."""

    model_config = ConfigDict(extra="ignore")

    read_file_max_chars: int = Field(default=20_000, ge=500)
    search_max_results: int = Field(default=50, ge=5)
    search_max_chars: int = Field(default=12_000, ge=1_000)
    list_files_max_entries: int = Field(default=300, ge=20)


class UiSettings(BaseModel):
    """Terminal behaviour."""

    model_config = ConfigDict(extra="ignore")

    show_progress: bool = True
    show_stream: bool = True
    color: bool = True


class TestSettings(BaseModel):
    """How test commands are discovered and run."""

    model_config = ConfigDict(extra="ignore")

    default_framework: str | None = None
    pytest_args: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(default=300.0, gt=0)


class MemorySettings(BaseModel):
    """SQLite memory location and retention."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    store_path: str = ""  # empty means default inside the data dir
    keep_sessions: int = Field(default=50, ge=1)


class DictSettings(BaseModel):
    """Raw environment overrides that are not structured."""

    model_config = ConfigDict(extra="ignore")

    values: dict[str, str] = Field(default_factory=dict)


class AgentConfig(BaseModel):
    """Top level configuration."""

    model_config = ConfigDict(extra="ignore")

    model: str = "qwen2.5:3b"
    ollama_host: str = "http://127.0.0.1:11434"
    timeout_seconds: float = Field(default=120.0, gt=0)
    max_iterations: int = Field(default=8, ge=1, le=50)
    max_tool_calls: int = Field(default=40, ge=1, le=500)
    max_context_chars: int = Field(default=120_000, ge=2_000)
    max_file_bytes: int = Field(default=200_000, ge=1_000)
    max_command_seconds: float = Field(default=180.0, gt=0)
    max_command_output_chars: int = Field(default=20_000, ge=1_000)
    context_compression_threshold: int = Field(default=80_000, ge=5_000)
    workspace: str = "."
    permissions: PermissionProfile = Field(default_factory=PermissionProfile)
    tools: ToolSettings = Field(default_factory=ToolSettings)
    ui: UiSettings = Field(default_factory=UiSettings)
    testing: TestSettings = Field(default_factory=TestSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    env: DictSettings = Field(default_factory=DictSettings)


def config_path() -> Path:
    """Return the user config file path (``local-agent.toml``)."""
    override = os.environ.get("LOCAL_AGENT_CONFIG")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "local-agent" / "config.toml"


def data_dir() -> Path:
    """Return the directory for database and logs."""
    override = os.environ.get("LOCAL_AGENT_DATA_DIR")
    if override:
        path = Path(override).expanduser()
    else:
        base = os.environ.get("XDG_DATA_HOME")
        if base:
            path = Path(base) / "local-agent"
        elif os.name == "nt":
            path = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "local-agent"
        else:
            path = Path.home() / ".local" / "share" / "local-agent"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_store_path() -> Path:
    return data_dir() / "agent.sqlite3"


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        import tomllib

        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except Exception as exc:  # malformed config should be reported, not hidden
        raise ValueError(f"Cannot read config {path}: {exc}") from exc


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from exc


def load_config(path: Path | None = None) -> AgentConfig:
    """Load configuration from TOML and environment variables.

    Environment variables win over the file, which suits CI and containers.
    """
    file_path = path or config_path()
    raw = _read_toml(file_path)
    server = raw.get("ollama", {}) if isinstance(raw, dict) else {}
    agent = raw.get("agent", {}) if isinstance(raw, dict) else {}
    tools_raw = raw.get("tools", {}) if isinstance(raw, dict) else {}
    ui_raw = raw.get("ui", {}) if isinstance(raw, dict) else {}
    test_raw = raw.get("testing", {}) if isinstance(raw, dict) else {}
    mem_raw = raw.get("memory", {}) if isinstance(raw, dict) else {}
    perm_raw = raw.get("permissions", {}) if isinstance(raw, dict) else {}

    cfg = AgentConfig(
        model=server.get("model", _env("LOCAL_AGENT_MODEL", agent.get("model", "qwen2.5:3b"))),
        ollama_host=_env("OLLAMA_HOST", server.get("host", "http://127.0.0.1:11434")),
        timeout_seconds=float(_env("LOCAL_AGENT_TIMEOUT", agent.get("timeout_seconds", 120))),
        max_iterations=_env_int("LOCAL_AGENT_MAX_ITERATIONS", int(agent.get("max_iterations", 8))),
        max_tool_calls=_env_int("LOCAL_AGENT_MAX_TOOL_CALLS", int(agent.get("max_tool_calls", 40))),
        max_context_chars=int(agent.get("max_context_chars", 120_000)),
        max_file_bytes=int(agent.get("max_file_bytes", 200_000)),
        max_command_seconds=float(agent.get("max_command_seconds", 180)),
        max_command_output_chars=int(agent.get("max_command_output_chars", 20_000)),
        workspace=str(agent.get("workspace", ".")),
        permissions=PermissionProfile(
            write_requires_approval=bool(perm_raw.get("write_requires_approval", True)),
            execute_requires_approval=bool(perm_raw.get("execute_requires_approval", True)),
            destructive_requires_confirmation=bool(
                perm_raw.get("destructive_requires_confirmation", True)
            ),
            allowed_commands=list(perm_raw.get("allowed_commands", [])),
            denied_commands=list(perm_raw.get("denied_commands", [])),
        ),
        tools=ToolSettings(
            read_file_max_chars=int(tools_raw.get("read_file_max_chars", 20_000)),
            search_max_results=int(tools_raw.get("search_max_results", 50)),
            search_max_chars=int(tools_raw.get("search_max_chars", 12_000)),
            list_files_max_entries=int(tools_raw.get("list_files_max_entries", 300)),
        ),
        ui=UiSettings(
            show_progress=bool(ui_raw.get("show_progress", True)),
            show_stream=bool(ui_raw.get("show_stream", True)),
            color=bool(ui_raw.get("color", True)),
        ),
        testing=TestSettings(
            default_framework=test_raw.get("default_framework"),
            pytest_args=list(test_raw.get("pytest_args", [])),
            timeout_seconds=float(test_raw.get("timeout_seconds", 300)),
        ),
        memory=MemorySettings(
            enabled=bool(mem_raw.get("enabled", True)),
            store_path=str(mem_raw.get("store_path", "")),
            keep_sessions=int(mem_raw.get("keep_sessions", 50)),
        ),
    )

    # Path checks: a workspace must exist and be a directory.
    workspace = Path(cfg.workspace).expanduser()
    if not workspace.exists():
        raise ValueError(f"Workspace does not exist: {workspace}")
    if not workspace.is_dir():
        raise ValueError(f"Workspace is not a directory: {workspace}")
    cfg.workspace = str(workspace.resolve())

    # Environment overrides for things that should not be edited by hand.
    if os.environ.get("LOCAL_AGENT_WORKSPACE"):
        cfg.workspace = str(Path(os.environ["LOCAL_AGENT_WORKSPACE"]).expanduser().resolve())
    return cfg


def save_config(cfg: AgentConfig, path: Path | None = None) -> Path:
    """Write the configuration to TOML. Returns the path written."""
    import tomli_w

    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    dump = cfg.model_dump()
    dump.pop("env", None)
    agent_keys = (
        "model",
        "timeout_seconds",
        "max_iterations",
        "max_tool_calls",
        "max_context_chars",
        "max_file_bytes",
        "max_command_seconds",
        "max_command_output_chars",
        "context_compression_threshold",
        "workspace",
    )
    data = {
        "ollama": {"host": dump["ollama_host"], "model": dump["model"]},
        "agent": {key: dump[key] for key in agent_keys},
        "permissions": dump["permissions"],
        "tools": dump["tools"],
        "ui": dump["ui"],
        "testing": dump["testing"],
        "memory": dump["memory"],
    }
    data = _drop_none(data)
    with target.open("wb") as handle:
        tomli_w.dump(data, handle)
    return target


def _drop_none(value: Any) -> Any:
    """TOML has no null value; remove None entries before writing."""
    if isinstance(value, dict):
        return {key: _drop_none(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_drop_none(item) for item in value]
    return value
