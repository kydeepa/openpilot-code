"""File backups and rollback.

Every overwrite stores the previous file content in SQLite before the new
content replaces it. A later rollback restores the latest backup for a path.
The backups live in the local data folder and never leave the machine.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from local_agent.security.exceptions import WorkspaceError
from local_agent.security.policy import is_sensitive_path
from local_agent.utils.paths import resolve_inside


@dataclass
class BackupRecord:
    id: int
    ts: str
    workspace: str
    path: str
    existed: bool
    content: str


def restore_backup(store: object, workspace: Path, relative: str) -> str:
    """Restore the newest backup for ``relative``. Returns a status message.

    Raises :class:`WorkspaceError` for paths outside the workspace and
    :class:`ValueError` when there is no backup or the path is sensitive.
    """
    target = resolve_inside(workspace, relative)
    if is_sensitive_path(target):
        raise ValueError(f"Refusing to restore a sensitive path: {relative}")
    backup = store.latest_backup(str(workspace.resolve()), relative)  # type: ignore[attr-defined]
    if backup is None:
        raise ValueError(f"No backup found for {relative}")
    if backup.existed:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".local-agent-tmp")
        try:
            tmp.write_text(backup.content, encoding="utf-8")
            os.replace(tmp, target)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise ValueError(f"Cannot restore {relative}: {exc}") from exc
        return f"Restored {relative} from backup {backup.id} ({backup.ts[:19]})"
    if target.exists():
        try:
            target.unlink()
        except OSError as exc:
            raise ValueError(f"Cannot remove {relative}: {exc}") from exc
    return f"Removed {relative} created by the agent (backup {backup.id})"


__all__ = ["BackupRecord", "WorkspaceError", "restore_backup"]
