"""Minimal ``.gitignore`` support.

Supports comments, blank lines, leading ``!`` negations, trailing slashes,
leading slashes, ``*``, ``?`` and ``**``. It is intentionally small: the goal
is to keep generated files out of model context, not to be a full git
implementation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class IgnoreRule:
    pattern: str
    regex: re.Pattern[str]
    negated: bool
    directory_only: bool


def _translate(pattern: str) -> str:
    """Translate a gitignore pattern body to a regex body (no anchors)."""
    # Escape regex metacharacters except glob characters we handle.
    escaped = re.sub(r"([.^$+{}()\[\]\\|])", r"\\\1", pattern)
    escaped = escaped.replace("**/", "(?:.*/)?")
    escaped = escaped.replace("**/", "(?:.*/)?")
    escaped = escaped.replace("*", "[^/]*").replace("?", "[^/]")
    return escaped


def compile_pattern(pattern: str) -> re.Pattern[str] | None:
    if pattern.startswith("/"):
        pattern = pattern[1:]
    anchored = "/" in pattern
    if pattern.startswith("**/"):
        pattern = pattern[3:]
        anchored = True
    body = _translate(pattern)
    if not anchored:
        body = r"(?:.*/)?" + body
    try:
        return re.compile("^" + body + "$")
    except re.error:
        return None


class GitignoreMatcher:
    """Evaluates ignore rules from several .gitignore files."""

    def __init__(self) -> None:
        self._rules: list[IgnoreRule] = []

    def add_file(self, gitignore: Path, base: Path | None = None) -> None:
        """Load one .gitignore file. Rules are relative to ``base``."""
        try:
            text = gitignore.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        base = base or gitignore.parent
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            negated = line.startswith("!")
            if negated:
                line = line[1:]
            directory_only = line.endswith("/")
            line = line.rstrip("/")
            if not line:
                continue
            # Patterns are always relative to the .gitignore location.
            rel_base = base.name if base else ""
            full = f"{rel_base}/{line}" if rel_base else line
            regex = compile_pattern(line)
            if regex is None:
                continue
            self._rules.append(
                IgnoreRule(
                    pattern=full,
                    regex=regex,
                    negated=negated,
                    directory_only=directory_only,
                )
            )

    def is_ignored(self, relative: str, is_directory: bool = False) -> bool:
        """Return True when the last matching rule ignores the path."""
        rel = relative.replace("\\", "/").strip("/")
        ignored = False
        for rule in self._rules:
            if rule.directory_only and not is_directory:
                # A directory rule ignores the directory and everything inside.
                if not re.match(r"^" + rule.regex.pattern[1:-1] + r"(?:/|$)", rel + "/"):
                    continue
            if rule.regex.match(rel):
                ignored = not rule.negated
        return ignored
