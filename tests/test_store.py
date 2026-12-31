"""SQLite store: sessions, messages, tasks, audit and clearing."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_agent.store.db import Store, StoreError


def test_session_and_messages(tmp_path: Path, workspace: Path):
    store = Store(tmp_path / "agent.sqlite3")
    session = store.create_session(str(workspace), "test-model", title="demo")
    assert store.get_session(session.id) is not None
    store.add_message(session.id, "user", "hello")
    store.add_message(session.id, "assistant", "hi")
    assert store.messages(session.id) == [("user", "hello"), ("assistant", "hi")]
    with pytest.raises(ValueError):
        store.add_message(session.id, "bogus", "x")


def test_task_lifecycle(tmp_path: Path, workspace: Path):
    store = Store(tmp_path / "agent.sqlite3")
    session = store.create_session(str(workspace), "test-model")
    task = store.create_task(session.id, "do a thing", str(workspace))
    assert task.status == "running"
    store.update_task(
        task.id,
        status="completed",
        iterations=2,
        tool_calls=3,
        files_changed=["a.py"],
        test_summary="1 passed",
        report="{}",
        finished_at="now",
    )
    loaded = store.get_task(task.id)
    assert loaded is not None
    assert loaded.status == "completed"
    assert loaded.files_changed == ["a.py"]
    assert loaded.iterations == 2
    with pytest.raises(StoreError):
        store.update_task(task.id, bogus="x")
    assert len(store.list_tasks(session.id)) == 1


def test_audit_and_clear(tmp_path: Path, workspace: Path):
    store = Store(tmp_path / "agent.sqlite3")
    store.add_audit(str(workspace), "read_file", "read", False, "denied", ".env", "read")
    rows = store.audit_rows(limit=10)
    assert len(rows) == 1
    assert rows[0].allowed is False
    assert rows[0].tool == "read_file"

    session = store.create_session(str(workspace), "m")
    store.add_message(session.id, "user", "x")
    store.create_task(session.id, "p", str(workspace))
    removed = store.clear_history()
    assert removed["sessions"] == 1
    assert removed["messages"] == 1
    assert removed["tasks"] == 1
    assert removed["audit"] == 1
    assert store.list_sessions() == []


def test_clear_history_can_keep_newest(tmp_path: Path, workspace: Path):
    store = Store(tmp_path / "agent.sqlite3")
    first = store.create_session(str(workspace), "m", title="one")
    second = store.create_session(str(workspace), "m", title="two")
    store.touch_session(second.id)
    removed = store.clear_history(keep_sessions=1)
    remaining = store.list_sessions()
    assert len(remaining) == 1
    assert remaining[0].id in {first.id, second.id}
    assert removed["sessions"] == 1


def test_project_summary(tmp_path: Path, workspace: Path):
    store = Store(tmp_path / "agent.sqlite3")
    assert store.get_project_summary(str(workspace)) == ""
    store.set_project_summary(str(workspace), "summary text")
    assert store.get_project_summary(str(workspace)) == "summary text"
