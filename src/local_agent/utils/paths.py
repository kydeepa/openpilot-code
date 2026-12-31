"""Workspace path handling and traversal protection."""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from local_agent.security.exceptions import WorkspaceError

__all__ = [
    "WorkspaceError",
    "resolve_inside",
    "normalize_relative",
    "ensure_within_tree",
    "relative_to_workspace",
    "has_parent_escape",
    "is_absolute_safe",
    "os_sep",
]


def resolve_inside(workspace: Path, relative: str | Path) -> Path:
    """Resolve ``relative`` and require it to stay inside ``workspace``.

    Raises :class:`WorkspaceError` on absolute paths, ``..`` escapes, symlinks
    that leave the workspace and any path that is not a file or directory
    inside the root.
    """
    root = workspace.resolve()
    candidate = Path(relative)
    if candidate.is_absolute():
        raise WorkspaceError(
            f"Absolute paths are not allowed: {candidate}. Give a path relative to the workspace."
        )
    resolved = (root / candidate).resolve()
    if not _is_inside(root, resolved):
        raise WorkspaceError(f"Path {candidate!r} resolves outside the workspace ({root}).")
    return resolved


def _is_inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def normalize_relative(relative: str) -> str:
    """Normalize a user supplied relative path for storage and display."""
    return Path(relative).as_posix().lstrip("/")


def ensure_within_tree(workspace: Path, candidates: Iterable[Path]) -> list[Path]:
    """Return the resolved candidates, raising if any leaves the workspace."""
    root = workspace.resolve()
    out: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        if not _is_inside(root, resolved):
            raise WorkspaceError(f"{candidate} resolves outside the workspace.")
        out.append(resolved)
    return out


def relative_to_workspace(workspace: Path, path: Path) -> str:
    """Return a POSIX relative path, or the absolute path if outside."""
    try:
        return path.resolve().relative_to(workspace.resolve()).as_posix()
    except ValueError:
        return str(path)


def has_parent_escape(relative: str) -> bool:
    """True when a relative path contains a parent segment."""
    return ".." in Path(relative).parts


def is_absolute_safe(path: str) -> bool:
    """True when ``path`` is relative (used for command working dirs)."""
    return not Path(path).is_absolute()


def os_sep() -> str:
    return os.sep
