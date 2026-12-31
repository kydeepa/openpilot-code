"""SQLite persistence for sessions, tasks, audit logs and project summaries."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL,
    iterations INTEGER NOT NULL DEFAULT 0,
    tool_calls INTEGER NOT NULL DEFAULT 0,
    files_changed TEXT NOT NULL DEFAULT '[]',
    test_summary TEXT NOT NULL DEFAULT '',
    report TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id, created_at);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    workspace TEXT NOT NULL,
    tool TEXT NOT NULL,
    action TEXT NOT NULL,
    allowed INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    path TEXT,
    level TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);

CREATE TABLE IF NOT EXISTS projects (
    workspace TEXT PRIMARY KEY,
    summary TEXT NOT NULL DEFAULT '',
    last_synced TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS backups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    workspace TEXT NOT NULL,
    path TEXT NOT NULL,
    existed INTEGER NOT NULL,
    content TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_backups_lookup ON backups(workspace, path, id);
"""


class StoreError(RuntimeError):
    """Raised when the database cannot be used."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class Session:
    id: str
    workspace: str
    model: str
    created_at: str
    updated_at: str
    title: str = ""
    summary: str = ""


@dataclass
class TaskRecord:
    id: str
    session_id: str
    prompt: str
    status: str
    iterations: int
    tool_calls: int
    files_changed: list[str]
    test_summary: str
    report: str
    created_at: str
    finished_at: str | None = None


@dataclass
class AuditRow:
    ts: str
    workspace: str
    tool: str
    action: str
    allowed: bool
    reason: str
    path: str | None
    level: str | None


@dataclass
class BackupRecord:
    id: int
    ts: str
    workspace: str
    path: str
    existed: bool
    content: str


def _normalize_rel(path: str) -> str:
    return path.replace("\\", "/").lstrip("./").strip("/")


TASK_FIELDS = {
    "status",
    "iterations",
    "tool_calls",
    "files_changed",
    "test_summary",
    "report",
    "finished_at",
}


class Store:
    """SQLite wrapper. Each method opens a short transaction."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._connect() as conn:
                conn.executescript(SCHEMA)
                conn.execute(
                    "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"Cannot open database {self.path}: {exc}") from exc

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # -------------------------------------------------------------- sessions

    def create_session(self, workspace: str, model: str, title: str = "") -> Session:
        now = _now()
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        session_id = f"{stamp}-{abs(hash(workspace)) % 10**8:08x}"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sessions(id, workspace, model, created_at, updated_at, title) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, workspace, model, now, now, title),
            )
        session = self.get_session(session_id)
        if session is None:  # pragma: no cover - insertion just succeeded
            raise StoreError("Created session could not be read back")
        return session

    def get_session(self, session_id: str) -> Session | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return self._row_to_session(row) if row else None

    def list_sessions(self, limit: int = 50) -> list[Session]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_session(r) for r in rows]

    def touch_session(
        self, session_id: str, title: str | None = None, summary: str | None = None
    ) -> None:
        assignments: list[str] = ["updated_at = ?"]
        values: list[Any] = [_now()]
        if title is not None:
            assignments.append("title = ?")
            values.append(title)
        if summary is not None:
            assignments.append("summary = ?")
            values.append(summary)
        values.append(session_id)
        with self._connect() as conn:
            conn.execute(f"UPDATE sessions SET {', '.join(assignments)} WHERE id = ?", values)

    def delete_session(self, session_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> Session:
        return Session(
            id=row["id"],
            workspace=row["workspace"],
            model=row["model"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            title=row["title"],
            summary=row["summary"],
        )

    # --------------------------------------------------------------- messages

    def add_message(self, session_id: str, role: str, content: str) -> int:
        if role not in {"system", "user", "assistant", "tool"}:
            raise ValueError(f"Invalid message role: {role!r}")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages(session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, content, _now()),
            )
            conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (_now(), session_id))
            return int(cur.lastrowid or 0)

    def messages(self, session_id: str, limit: int = 200) -> list[tuple[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        return [(r["role"], r["content"]) for r in reversed(rows)]

    # ----------------------------------------------------------------- tasks

    def create_task(self, session_id: str, prompt: str, workspace: str) -> TaskRecord:
        task_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")[-20:]
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO tasks(id, session_id, prompt, status, iterations, tool_calls, "
                "files_changed, test_summary, report, created_at) "
                "VALUES (?, ?, ?, 'running', 0, 0, '[]', '', '', ?)",
                (task_id, session_id, prompt, now),
            )
        task = self.get_task(task_id)
        if task is None:  # pragma: no cover
            raise StoreError("Created task could not be read back")
        return task

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    def update_task(self, task_id: str, **fields: Any) -> None:
        unknown = set(fields) - TASK_FIELDS
        if unknown:
            raise StoreError(f"Cannot update task fields: {sorted(unknown)}")
        if not fields:
            return
        assignments = ", ".join(f"{key} = ?" for key in fields)
        values: list[Any] = []
        for key, value in fields.items():
            values.append(json.dumps(value) if key == "files_changed" else value)
        values.append(task_id)
        with self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {assignments} WHERE id = ?", values)

    def list_tasks(self, session_id: str | None = None, limit: int = 50) -> list[TaskRecord]:
        sql = "SELECT * FROM tasks"
        params: list[Any] = []
        if session_id:
            sql += " WHERE session_id = ?"
            params.append(session_id)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_task(r) for r in rows]

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> TaskRecord:
        try:
            files = json.loads(row["files_changed"] or "[]")
        except json.JSONDecodeError:
            files = []
        if not isinstance(files, list):
            files = []
        return TaskRecord(
            id=row["id"],
            session_id=row["session_id"],
            prompt=row["prompt"],
            status=row["status"],
            iterations=row["iterations"],
            tool_calls=row["tool_calls"],
            files_changed=[str(f) for f in files],
            test_summary=row["test_summary"] or "",
            report=row["report"] or "",
            created_at=row["created_at"],
            finished_at=row["finished_at"],
        )

    # ----------------------------------------------------------------- audit

    def add_audit(
        self,
        workspace: str,
        tool: str,
        action: str,
        allowed: bool,
        reason: str = "",
        path: str | None = None,
        level: str | None = None,
    ) -> None:
        from local_agent.utils.text import redact_secrets

        with self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_log(ts, workspace, tool, action, allowed, reason, path, level) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _now(),
                    workspace,
                    tool,
                    redact_secrets(action),
                    int(allowed),
                    redact_secrets(reason),
                    redact_secrets(path) if path else path,
                    level,
                ),
            )

    def audit_rows(self, limit: int = 100, workspace: str | None = None) -> list[AuditRow]:
        sql = "SELECT * FROM audit_log"
        params: list[Any] = []
        if workspace:
            sql += " WHERE workspace = ?"
            params.append(workspace)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            AuditRow(
                ts=r["ts"],
                workspace=r["workspace"],
                tool=r["tool"],
                action=r["action"],
                allowed=bool(r["allowed"]),
                reason=r["reason"],
                path=r["path"],
                level=r["level"],
            )
            for r in rows
        ]

    # ---------------------------------------------------------------- backups

    def save_backup(self, workspace: str, path: str, content: str | None) -> int:
        """Store the previous content of ``path``. ``None`` means it was new."""
        relative = _normalize_rel(path)
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO backups(ts, workspace, path, existed, content) VALUES (?, ?, ?, ?, ?)",
                (_now(), str(workspace), relative, int(content is not None), content or ""),
            )
            return int(cur.lastrowid or 0)

    def latest_backup(self, workspace: str, path: str) -> BackupRecord | None:
        relative = _normalize_rel(path)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM backups WHERE workspace = ? AND path = ? ORDER BY id DESC LIMIT 1",
                (str(workspace), relative),
            ).fetchone()
        return self._row_to_backup(row) if row else None

    def list_backups(self, workspace: str, limit: int = 50) -> list[BackupRecord]:
        """Latest backup per path, newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT b.* FROM backups b JOIN ("
                "  SELECT path, MAX(id) AS max_id FROM backups WHERE workspace = ? "
                "  GROUP BY path"
                ") latest ON b.id = latest.max_id ORDER BY b.id DESC LIMIT ?",
                (str(workspace), limit),
            ).fetchall()
        return [self._row_to_backup(r) for r in rows]

    @staticmethod
    def _row_to_backup(row: sqlite3.Row) -> BackupRecord:
        return BackupRecord(
            id=row["id"],
            ts=row["ts"],
            workspace=row["workspace"],
            path=row["path"],
            existed=bool(row["existed"]),
            content=row["content"],
        )

    # --------------------------------------------------------------- projects

    def set_project_summary(self, workspace: str, summary: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO projects(workspace, summary, last_synced) VALUES (?, ?, ?) "
                "ON CONFLICT(workspace) DO UPDATE SET summary = excluded.summary, "
                "last_synced = excluded.last_synced",
                (workspace, summary, _now()),
            )

    def get_project_summary(self, workspace: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT summary FROM projects WHERE workspace = ?", (workspace,)
            ).fetchone()
        return row["summary"] if row else ""

    # ----------------------------------------------------------------- clear

    def clear_history(self, keep_sessions: int = 0) -> dict[str, int]:
        """Delete history. With ``keep_sessions`` the newest sessions stay."""
        removed = {
            "sessions": 0,
            "messages": 0,
            "tasks": 0,
            "audit": 0,
            "projects": 0,
            "backups": 0,
        }
        with self._connect() as conn:
            if keep_sessions > 0:
                keep_ids = [
                    r["id"]
                    for r in conn.execute(
                        "SELECT id FROM sessions ORDER BY updated_at DESC LIMIT ?",
                        (keep_sessions,),
                    ).fetchall()
                ]
                placeholders = ",".join("?" for _ in keep_ids) or "''"
                removed["messages"] = conn.execute(
                    f"DELETE FROM messages WHERE session_id NOT IN ({placeholders})",
                    keep_ids,
                ).rowcount
                removed["tasks"] = conn.execute(
                    f"DELETE FROM tasks WHERE session_id NOT IN ({placeholders})",
                    keep_ids,
                ).rowcount
                removed["sessions"] = conn.execute(
                    f"DELETE FROM sessions WHERE id NOT IN ({placeholders})", keep_ids
                ).rowcount
            else:
                for table, key in (
                    ("messages", "messages"),
                    ("tasks", "tasks"),
                    ("sessions", "sessions"),
                ):
                    removed[key] = conn.execute(f"DELETE FROM {table}").rowcount
                removed["audit"] = conn.execute("DELETE FROM audit_log").rowcount
                removed["projects"] = conn.execute("DELETE FROM projects").rowcount
                removed["backups"] = conn.execute("DELETE FROM backups").rowcount
        return removed

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc_info: object) -> None:
        pass
