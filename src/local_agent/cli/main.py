"""Command line interface for local-agent."""

from __future__ import annotations

import asyncio
import json
import platform
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import typer

from local_agent import (
    APP_NAME,
    APP_TAGLINE,
    DEFAULT_MODEL,
    RECOMMENDED_MODEL,
    __version__,
)
from local_agent.agents.loop import AgentLoop, LoopResult
from local_agent.cli import ui
from local_agent.config.settings import (
    AgentConfig,
    config_path,
    data_dir,
    default_store_path,
    load_config,
    save_config,
)
from local_agent.models.ollama import OllamaProvider
from local_agent.security.policy import PolicyEngine
from local_agent.store.backups import restore_backup
from local_agent.store.db import Store
from local_agent.tools.base import ToolContext
from local_agent.tools.registry import ToolRegistry
from local_agent.tools.tests_tool import detect_tests
from local_agent.types import AgentEvent
from local_agent.utils.paths import WorkspaceError

app = typer.Typer(
    name=APP_NAME,
    help=f"{APP_TAGLINE}. Works with a local Ollama server. No cloud, no paid APIs.",
    no_args_is_help=True,
    add_completion=False,
)

KNOWN_COMMANDS = {
    "init",
    "doctor",
    "models",
    "status",
    "history",
    "config",
    "run",
    "task",
    "interactive",
    "rollback",
    "version",
}


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"{APP_NAME} {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """Root callback. Real work happens in the commands."""


# --------------------------------------------------------------------- helpers


def build_store(config: AgentConfig) -> Store | None:
    """Open the SQLite store unless memory is disabled in the config."""
    if not config.memory.enabled:
        return None
    path = (
        Path(config.memory.store_path).expanduser()
        if config.memory.store_path
        else default_store_path()
    )
    return Store(path)


def _approval_callback(yes: bool):
    if yes:
        return lambda tool, detail: True
    return lambda tool, detail: ui.confirm(f"Allow {tool} on {detail}?", default=False)


def _confirmation_callback(yes: bool):
    if yes:
        return lambda tool, detail: True
    return lambda tool, detail: ui.confirm_force(f"Confirm {tool}: {detail}")


def _make_context(
    config: AgentConfig,
    workspace: Path,
    store: Store | None,
    *,
    yes: bool,
) -> ToolContext:
    policy = PolicyEngine(
        workspace=workspace,
        write_requires_approval=config.permissions.write_requires_approval,
        execute_requires_approval=config.permissions.execute_requires_approval,
        destructive_requires_confirmation=config.permissions.destructive_requires_confirmation,
        approval_callback=_approval_callback(yes),
        confirmation_callback=_confirmation_callback(yes),
        allowed_commands=list(config.permissions.allowed_commands),
        denied_commands=list(config.permissions.denied_commands),
    )
    return ToolContext(
        workspace=workspace,
        policy=policy,
        store=store,
        max_file_bytes=config.max_file_bytes,
        max_command_seconds=config.max_command_seconds,
        max_command_output_chars=config.max_command_output_chars,
        max_read_chars=config.tools.read_file_max_chars,
        max_search_results=config.tools.search_max_results,
        max_search_chars=config.tools.search_max_chars,
        max_list_entries=config.tools.list_files_max_entries,
        testing_framework=config.testing.default_framework,
        testing_args=config.testing.pytest_args,
        testing_timeout=config.testing.timeout_seconds,
        approval_callback=_approval_callback(yes),
        confirmation_callback=_confirmation_callback(yes),
    )


def _progress_printer(show_progress: bool, show_stream: bool):
    state = {"streaming": False}

    def printer(event: AgentEvent) -> None:
        if event.stage == "token":
            if show_stream:
                state["streaming"] = True
                ui.stream_print(event.message)
            return
        if state["streaming"]:
            ui.console.print()
            state["streaming"] = False
        if not show_progress:
            if event.stage == "error":
                ui.error(event.message)
            return
        if event.stage == "start":
            ui.info(event.message)
        elif event.stage == "model":
            ui.console.print(f"[cyan]{event.message}[/cyan]")
        elif event.stage == "error":
            ui.error(event.message)
        elif event.stage == "answer":
            ui.console.print(f"[green]{event.message}[/green]")
        elif event.stage == "diff":
            ui.diff_panel(event.message)
        elif event.stage in ("inspect", "plan", "test"):
            ui.step(1, 1, event.message)
        elif event.stage in ("tool", "tool_result", "test_result", "limit", "cancel"):
            ui.info(f"{event.stage}: {event.message}")
        else:
            ui.info(f"{event.stage}: {event.message}")

    return printer


def _persist_result(
    store: Store | None,
    session_id: str | None,
    task_record_id: str | None,
    task: str,
    result: LoopResult,
) -> None:
    if store is None:
        return
    report = result.report
    payload = {
        "task": task,
        "iterations": report.iterations,
        "tool_calls": report.tool_calls,
        "changes": report.changes,
        "test_summary": report.test_summary,
        "status": report.status,
        "notes": report.notes,
    }
    try:
        if task_record_id:
            store.update_task(
                task_record_id,
                status=report.status,
                iterations=report.iterations,
                tool_calls=report.tool_calls,
                files_changed=report.changes,
                test_summary=report.test_summary or "",
                report=json.dumps(payload, ensure_ascii=False),
                finished_at=datetime.now(UTC).isoformat(),
            )
        if session_id:
            store.add_message(session_id, "user", task)
            store.add_message(
                session_id,
                "assistant",
                json.dumps(payload, ensure_ascii=False),
            )
    except Exception as exc:  # persistence must not hide the run result
        ui.warning(f"Could not save history: {exc}")


async def _execute_task(
    config: AgentConfig,
    workspace: Path,
    task: str,
    *,
    yes: bool,
    stream: bool = True,
    show_progress: bool = True,
    session_id: str | None = None,
    history: list[dict[str, str]] | None = None,
) -> LoopResult:
    store = build_store(config)
    task_record_id: str | None = None
    try:
        if store is not None:
            if session_id is None:
                session = store.create_session(str(workspace), config.model, title=task[:80])
                session_id = session.id
            record = store.create_task(session_id, task, str(workspace))
            task_record_id = record.id
        context = _make_context(config, workspace, store, yes=yes)
        registry = ToolRegistry(context)
        provider = OllamaProvider(host=config.ollama_host, timeout_seconds=config.timeout_seconds)
        loop = AgentLoop(
            provider=provider,
            registry=registry,
            config=config,
            store=store,
            workspace=workspace,
        )
        loop.on_progress(_progress_printer(show_progress, stream))
        result: LoopResult
        try:
            result = await loop.run(task, history or [])
        finally:
            await provider.close()
        _persist_result(store, session_id, task_record_id, task, result)
        return result
    finally:
        if store is not None:
            store.__exit__(None, None, None)


def _print_report(original_task: str, result: LoopResult, workspace: Path) -> None:
    report = result.report
    ui.console.print()
    status = report.status
    if status == "completed":
        ui.success(f"Status: {status}")
    elif status in ("cancelled", "limit"):
        ui.warning(f"Status: {status}")
    else:
        ui.error(f"Status: {status}")
    pairs: list[tuple[str, str]] = [
        ("Task", original_task),
        ("Workspace", str(workspace)),
        ("Iterations", str(report.iterations)),
        ("Tool calls", str(report.tool_calls)),
        ("Files changed", ", ".join(report.changes) if report.changes else "none"),
        ("Tests", report.test_summary or "not run"),
    ]
    if report.notes:
        pairs.append(("Notes", "; ".join(report.notes)))
    ui.kv_table(pairs, title="Run report")


def _resolve_workspace(config: AgentConfig, override: str | None) -> Path:
    value = override or config.workspace
    path = Path(value).expanduser()
    if not path.exists():
        ui.error(f"Workspace does not exist: {path}")
        raise typer.Exit(code=1)
    if not path.is_dir():
        ui.error(f"Workspace is not a directory: {path}")
        raise typer.Exit(code=1)
    return path.resolve()


def _load_config_or_exit() -> AgentConfig:
    try:
        return load_config()
    except ValueError as exc:
        ui.error(str(exc))
        ui.info(f"Run `local-agent init` or set the workspace in {config_path()} and try again.")
        raise typer.Exit(code=1) from exc


def _one_shot(
    task: str,
    *,
    model: str | None,
    yes: bool,
    stream: bool,
    max_iterations: int | None,
    workspace: str | None,
) -> None:
    config = _load_config_or_exit()
    ws = _resolve_workspace(config, workspace)
    updates: dict[str, Any] = {"workspace": str(ws)}
    if model:
        updates["model"] = model
    if max_iterations is not None:
        if max_iterations < 1:
            ui.error("--max-iterations must be at least 1")
            raise typer.Exit(code=1)
        updates["max_iterations"] = max_iterations
    if yes:
        updates["permissions"] = config.permissions.model_copy(
            update={
                "write_requires_approval": False,
                "execute_requires_approval": False,
            }
        )
    config = config.model_copy(update=updates)
    ui.banner(config.model, str(ws))
    result = asyncio.run(
        _execute_task(
            config,
            ws,
            task,
            yes=yes,
            stream=stream and config.ui.show_stream,
            show_progress=config.ui.show_progress,
        )
    )
    _print_report(task, result, ws)
    if result.report.status in ("error", "timeout", "tests_failed"):
        raise typer.Exit(code=1)


# -------------------------------------------------------------------- commands


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(f"{APP_NAME} {__version__}")


@app.command()
def init(
    model: str = typer.Option(DEFAULT_MODEL, "--model", "-m", help="Default model."),
    workspace: str | None = typer.Option(
        None, "--workspace", "-w", help="Default workspace folder."
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing config."),
) -> None:
    """Create a config file and check the local setup."""
    path = config_path()
    if path.exists() and not force:
        ui.warning(f"Config already exists: {path}")
        ui.info("Use --force to overwrite it.")
    else:
        ws = Path(workspace or ".").expanduser().resolve()
        if not ws.exists() or not ws.is_dir():
            ui.error(f"Workspace is not a directory: {ws}")
            raise typer.Exit(code=1)
        config = AgentConfig(model=model, workspace=str(ws))
        written = save_config(config, path)
        ui.success(f"Wrote config: {written}")
    ui.info(f"Data folder: {data_dir()}")
    ui.info(f"Recommended model: {RECOMMENDED_MODEL}")
    ui.info("Next: start Ollama, run `ollama pull qwen2.5:3b`, then `local-agent doctor`.")


@app.command()
def doctor() -> None:
    """Check Python, Ollama, config, data folder, git and tests."""
    ok = True
    ui.kv_table(
        [
            ("local-agent", __version__),
            ("Python", platform.python_version()),
            ("Platform", platform.platform()),
            ("Config", str(config_path())),
            ("Data folder", str(data_dir())),
        ],
        title="Environment",
    )
    ui.success("Python version is supported.")

    try:
        config = load_config()
        ui.success(f"Config loaded. Model={config.model} Host={config.ollama_host}")
    except ValueError as exc:
        ui.error(str(exc))
        config = None
        ok = False

    host = config.ollama_host if config else "http://127.0.0.1:11434"
    provider = OllamaProvider(host=host, timeout_seconds=15.0)

    async def _check() -> tuple[bool, str, list[dict[str, Any]]]:
        try:
            healthy, message = await provider.check_health()
            models: list[dict[str, Any]] = []
            if healthy:
                try:
                    models = await provider.list_models()
                except Exception as exc:
                    message += f" (model list failed: {exc})"
            return healthy, message, models
        finally:
            await provider.close()

    healthy, message, models = asyncio.run(_check())
    if healthy:
        ui.success(message)
        wanted = config.model if config else DEFAULT_MODEL
        names = [m.get("name") or m.get("model") for m in models]
        if wanted in names:
            ui.success(f"Model available: {wanted}")
        else:
            ui.warning(
                f"Model {wanted!r} not found. Available: {', '.join(names) or 'none'}. "
                f"Run: ollama pull {wanted}"
            )
    else:
        ui.error(message)
        ok = False

    data_ok = False
    try:
        probe = data_dir() / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        data_ok = True
    except OSError as exc:
        ui.error(f"Data folder is not writable: {exc}")
        ok = False
    if data_ok:
        ui.success("Data folder is writable.")

    if shutil.which("git") is None:
        ui.warning("git is not on PATH. git_status and git_diff will report a problem.")
    else:
        ui.success("git is available.")
    if config is not None:
        workspace = Path(config.workspace)
        if workspace.is_dir():
            plan = detect_tests(workspace)
            if plan:
                ui.success(
                    f"Tests detected: {plan.framework} ({' '.join(plan.command)}), "
                    f"reason: {plan.reason}"
                )
            else:
                ui.warning("No tests detected in the workspace.")
        else:
            ui.error(f"Workspace does not exist: {workspace}")
            ok = False
    raise typer.Exit(code=0 if ok else 1)


@app.command()
def models() -> None:
    """List the models installed in the local Ollama server."""
    config = _load_config_or_exit()
    provider = OllamaProvider(host=config.ollama_host, timeout_seconds=config.timeout_seconds)

    async def _list() -> list[dict[str, Any]]:
        try:
            return await provider.list_models()
        finally:
            await provider.close()

    try:
        available = asyncio.run(_list())
    except Exception as exc:
        ui.error(f"Cannot list models: {exc}")
        raise typer.Exit(code=1) from exc
    if not available:
        ui.warning("No models installed. Run: ollama pull qwen2.5:3b")
        raise typer.Exit(code=1)
    rows = []
    for item in available:
        name = item.get("name") or item.get("model") or ""
        marker = "*" if name == config.model else ""
        size = item.get("size_bytes") or 0
        size_text = f"{size / 1_000_000_000:.1f} GB" if size else ""
        rows.append((marker, name, size_text, item.get("parameter_size", "")))
    ui.table(
        f"Ollama models at {config.ollama_host}",
        ["", "Model", "Size", "Parameters"],
        rows,
    )
    ui.info(f"Current model: {config.model}. Recommended: {RECOMMENDED_MODEL}")


@app.command()
def status() -> None:
    """Show the current configuration, workspace and stored history."""
    config = _load_config_or_exit()
    ui.kv_table(
        [
            ("Version", __version__),
            ("Model", config.model),
            ("Ollama host", config.ollama_host),
            ("Workspace", config.workspace),
            ("Config file", str(config_path())),
            ("Data folder", str(data_dir())),
            ("Max iterations", str(config.max_iterations)),
            ("Max tool calls", str(config.max_tool_calls)),
            (
                "Approvals",
                f"write={config.permissions.write_requires_approval} "
                f"execute={config.permissions.execute_requires_approval}",
            ),
        ],
        title="Local agent status",
    )
    store = build_store(config)
    if store is None:
        ui.info("Memory is disabled in the config.")
        return
    try:
        sessions = store.list_sessions(limit=1)
        tasks = store.list_tasks(limit=1)
        audit = store.audit_rows(limit=1)
        ui.kv_table(
            [
                ("Store", str(store.path)),
                ("Sessions", str(len(store.list_sessions(limit=1000)))),
                ("Tasks", str(len(store.list_tasks(limit=1000)))),
                ("Audit rows", str(len(store.audit_rows(limit=1000)))),
                ("Latest session", sessions[0].id if sessions else "none"),
                ("Latest task", tasks[0].prompt[:60] if tasks else "none"),
                ("Latest audit", f"{audit[0].tool}: {audit[0].reason[:60]}" if audit else "none"),
            ],
            title="History store",
        )
    finally:
        store.__exit__(None, None, None)


@app.command()
def history(
    limit: int = typer.Option(20, "--limit", "-n", min=1, max=200),
    clear: bool = typer.Option(False, "--clear", help="Delete stored history."),
    keep: int = typer.Option(0, "--keep", min=0, help="Keep the newest N sessions."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask before clearing."),
) -> None:
    """Show past tasks, sessions and audit decisions. Or clear them."""
    config = _load_config_or_exit()
    store = build_store(config)
    if store is None:
        ui.info("Memory is disabled in the config.")
        return
    try:
        if clear:
            if not yes and not ui.confirm("Delete stored history?", default=False):
                ui.info("Nothing was deleted.")
                return
            removed = store.clear_history(keep_sessions=keep)
            ui.success("Removed " + ", ".join(f"{count} {name}" for name, count in removed.items()))
            return
        sessions = store.list_sessions(limit=limit)
        ui.table(
            "Sessions",
            ["ID", "Updated", "Model", "Workspace", "Title"],
            [(s.id, s.updated_at[:19], s.model, s.workspace, s.title or "-") for s in sessions]
            or [("-", "-", "-", "-", "no sessions yet")],
        )
        tasks = store.list_tasks(limit=limit)
        ui.table(
            "Tasks",
            ["ID", "Status", "Iterations", "Tool calls", "Prompt"],
            [(t.id, t.status, t.iterations, t.tool_calls, t.prompt[:80]) for t in tasks]
            or [("-", "-", "-", "-", "no tasks yet")],
        )
        audit = store.audit_rows(limit=limit)
        if audit:
            ui.table(
                "Recent audit decisions",
                ["Time", "Tool", "Allowed", "Reason", "Path"],
                [
                    (
                        row.ts[:19],
                        row.tool,
                        "yes" if row.allowed else "no",
                        row.reason[:60],
                        row.path or "-",
                    )
                    for row in audit
                ],
            )
    finally:
        store.__exit__(None, None, None)


_SETTABLE: dict[str, str] = {
    "model": "str",
    "ollama_host": "str",
    "workspace": "str",
    "timeout_seconds": "float",
    "max_iterations": "int",
    "max_tool_calls": "int",
    "max_file_bytes": "int",
    "max_command_seconds": "float",
    "max_command_output_chars": "int",
    "default_framework": "str",
}


def _convert(key: str, raw: str) -> Any:
    kind = _SETTABLE[key]
    if kind == "bool":
        value = raw.strip().lower()
        if value in ("1", "true", "yes", "on"):
            return True
        if value in ("0", "false", "no", "off"):
            return False
        raise ValueError(f"{key} must be true or false")
    if kind == "int":
        return int(raw)
    if kind == "float":
        return float(raw)
    return raw


def _apply_setting(config: AgentConfig, key: str, raw: str) -> AgentConfig:
    if key not in _SETTABLE:
        raise ValueError(f"Unknown setting {key!r}. Known: {', '.join(sorted(_SETTABLE))}")
    value = _convert(key, raw)
    if key == "default_framework":
        config.testing.default_framework = value if value else None
    else:
        setattr(config, key, value)
    if key == "workspace":
        ws = Path(config.workspace).expanduser()
        if not ws.exists() or not ws.is_dir():
            raise ValueError(f"Workspace is not a directory: {ws}")
        config.workspace = str(ws.resolve())
    return AgentConfig.model_validate(config.model_dump())


@app.command()
def config(
    set_value: list[str] = typer.Option(
        [],
        "--set",
        metavar="KEY=VALUE",
        help="Change a setting and save it. Repeat for more settings.",
    ),
    show: bool = typer.Option(False, "--show", help="Print the current config."),
) -> None:
    """Show or change the local configuration."""
    cfg = _load_config_or_exit()
    if not set_value:
        ui.kv_table(
            [
                ("Config file", str(config_path())),
                ("model", cfg.model),
                ("ollama_host", cfg.ollama_host),
                ("workspace", cfg.workspace),
                ("timeout_seconds", str(cfg.timeout_seconds)),
                ("max_iterations", str(cfg.max_iterations)),
                ("max_tool_calls", str(cfg.max_tool_calls)),
                ("max_file_bytes", str(cfg.max_file_bytes)),
                ("max_command_seconds", str(cfg.max_command_seconds)),
                ("max_command_output_chars", str(cfg.max_command_output_chars)),
                ("default_framework", str(cfg.testing.default_framework or "auto")),
            ],
            title="Configuration",
        )
        if show:
            ui.console.print(json.dumps(cfg.model_dump(), indent=2, default=str))
        return
    changed: list[str] = []
    try:
        for item in set_value:
            if "=" not in item:
                raise ValueError(f"Expected KEY=VALUE, got {item!r}")
            key, raw = item.split("=", 1)
            cfg = _apply_setting(cfg, key.strip(), raw.strip())
            changed.append(key.strip())
    except ValueError as exc:
        ui.error(str(exc))
        raise typer.Exit(code=1) from exc
    written = save_config(cfg)
    ui.success(f"Saved {', '.join(changed)} to {written}")


@app.command()
def run(
    task: list[str] = typer.Argument(..., help="What the agent should do."),
    model: str | None = typer.Option(None, "--model", "-m", help="Model to use."),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Approve edits and commands without asking."
    ),
    stream: bool = typer.Option(True, "--stream/--no-stream", help="Stream model output."),
    max_iterations: int | None = typer.Option(
        None, "--max-iterations", min=1, max=50, help="Step limit for this run."
    ),
    workspace: str | None = typer.Option(
        None, "--workspace", "-w", help="Workspace folder for this run."
    ),
) -> None:
    """Run one task in the workspace."""
    _one_shot(
        " ".join(task).strip(),
        model=model,
        yes=yes,
        stream=stream,
        max_iterations=max_iterations,
        workspace=workspace,
    )


@app.command("task", hidden=True)
def task_alias(
    task: list[str] = typer.Argument(..., help="What the agent should do."),
    model: str | None = typer.Option(None, "--model", "-m"),
    yes: bool = typer.Option(False, "--yes", "-y"),
    stream: bool = typer.Option(True, "--stream/--no-stream"),
    max_iterations: int | None = typer.Option(None, "--max-iterations", min=1, max=50),
    workspace: str | None = typer.Option(None, "--workspace", "-w"),
) -> None:
    """Alias for `run`."""
    _one_shot(
        " ".join(task).strip(),
        model=model,
        yes=yes,
        stream=stream,
        max_iterations=max_iterations,
        workspace=workspace,
    )


@app.command()
def interactive(
    model: str | None = typer.Option(None, "--model", "-m"),
    yes: bool = typer.Option(False, "--yes", "-y"),
    workspace: str | None = typer.Option(None, "--workspace", "-w"),
) -> None:
    """Start an interactive session with several tasks."""
    cfg = _load_config_or_exit()
    ws = _resolve_workspace(cfg, workspace)
    updates: dict[str, Any] = {"workspace": str(ws)}
    if model:
        updates["model"] = model
    if yes:
        updates["permissions"] = cfg.permissions.model_copy(
            update={
                "write_requires_approval": False,
                "execute_requires_approval": False,
            }
        )
    cfg = cfg.model_copy(update=updates)
    ui.banner(cfg.model, str(ws))
    ui.info("Type a task, or a command: /help /status /history /clear /model <name> /quit")
    store = build_store(cfg)
    session_id: str | None = None
    history_rows: list[dict[str, str]] = []
    try:
        while True:
            try:
                line = input("\nlocal-agent> ").strip()
            except (EOFError, KeyboardInterrupt):
                ui.console.print()
                break
            if not line:
                continue
            if line in ("/quit", "/exit", "quit", "exit"):
                break
            if line == "/help":
                ui.info(
                    "Commands: /status, /history, /clear, /model <name>, /quit. "
                    "Anything else is a task for the agent."
                )
                continue
            if line == "/status":
                ui.kv_table(
                    [
                        ("Model", cfg.model),
                        ("Workspace", str(ws)),
                        ("Session", session_id or "none yet"),
                    ]
                )
                continue
            if line == "/model":
                ui.info(f"Current model: {cfg.model}")
                continue
            if line.startswith("/model "):
                cfg = cfg.model_copy(update={"model": line.split(" ", 1)[1].strip()})
                ui.success(f"Model set to {cfg.model}")
                continue
            if line == "/history":
                if store is None:
                    ui.info("Memory is disabled.")
                else:
                    for item in store.list_tasks(session_id=session_id, limit=10):
                        ui.info(f"{item.status:9} {item.prompt[:80]}")
                continue
            if line == "/clear":
                history_rows = []
                ui.success("Conversation context cleared. Stored history is kept.")
                continue
            result = asyncio.run(
                _execute_task(
                    cfg,
                    ws,
                    line,
                    yes=yes,
                    stream=True,
                    session_id=session_id,
                    history=history_rows,
                )
            )
            _print_report(line, result, ws)
            history_rows.append({"role": "user", "content": line})
            history_rows.append(
                {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "status": result.report.status,
                            "changes": result.report.changes,
                            "test_summary": result.report.test_summary,
                            "notes": result.report.notes,
                        }
                    ),
                }
            )
            if store is not None:
                sessions = store.list_sessions(limit=1)
                session_id = sessions[0].id if sessions else session_id
    finally:
        if store is not None:
            store.__exit__(None, None, None)


@app.command()
def rollback(
    path: str | None = typer.Argument(None, help="File to restore from its latest backup."),
    list_backups: bool = typer.Option(
        False, "--list", help="List the latest backup for each file."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask before restoring."),
) -> None:
    """List or restore file backups made by the agent before an edit."""
    config = _load_config_or_exit()
    ws = _resolve_workspace(config, None)
    store = build_store(config)
    if store is None:
        ui.error("Memory is disabled in the config, so no backups are stored.")
        raise typer.Exit(code=1)
    try:
        records = store.list_backups(str(ws), limit=100)
        if list_backups or path is None:
            if not records:
                ui.info("No backups stored for this workspace.")
                return
            ui.table(
                "Backups",
                ["ID", "Time", "Path", "Rollback action"],
                [
                    (
                        record.id,
                        record.ts[:19],
                        record.path,
                        "restore old content" if record.existed else "remove new file",
                    )
                    for record in records
                ],
            )
            ui.info("Run `local-agent rollback <path>` to restore the latest backup.")
            return
        backup = store.latest_backup(str(ws), path)
        if backup is None:
            ui.error(f"No backup found for {path}")
            raise typer.Exit(code=1)
        action = "Restore" if backup.existed else "Remove"
        if not yes and not ui.confirm(
            f"{action} {path} from backup {backup.id} ({backup.ts[:19]})?",
            default=False,
        ):
            ui.info("Nothing was changed.")
            return
        ui.success(restore_backup(store, ws, path))
    except (ValueError, WorkspaceError) as exc:
        ui.error(str(exc))
        raise typer.Exit(code=1) from exc
    finally:
        store.__exit__(None, None, None)


def _normalize_argv(argv: list[str]) -> list[str]:
    """Allow `local-agent "task"` as a shortcut for `local-agent run "task"`."""
    if not argv:
        return argv
    first = argv[0]
    if first in KNOWN_COMMANDS or first in ("--help", "-h", "--version", "-V"):
        return argv
    if first.startswith("-"):
        return argv
    return ["run", *argv]


def main(argv: list[str] | None = None) -> None:
    """Console script entry point."""
    args = _normalize_argv(list(sys.argv[1:] if argv is None else argv))
    try:
        app(args=args, prog_name=APP_NAME)
    except KeyboardInterrupt:
        ui.error("Interrupted.")
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
