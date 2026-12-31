"""Workspace detection, directory tree generation, file discovery and metadata."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from local_agent.repo.gitignore import GitignoreMatcher
from local_agent.repo.language import detect_language
from local_agent.security.policy import (
    EXCLUDED_DIRECTORIES,
    EXCLUDED_FILENAMES,
    is_sensitive_path,
)

DEFAULT_IGNORE_NAMES: tuple[str, ...] = tuple(sorted(EXCLUDED_DIRECTORIES))

SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        "coverage",
        ".next",
        ".nuxt",
        "target",
        ".tox",
        ".idea",
        ".vscode",
        "vendor",
        ".gradle",
        "Pods",
        "DerivedData",
    }
)


@dataclass
class ScanOptions:
    max_entries: int = 2_000
    max_depth: int = 8
    respect_gitignore: bool = True
    include_hidden: bool = False
    include_locks: bool = False
    max_file_bytes: int = 200_000


@dataclass
class FileEntry:
    relative: str
    absolute: Path
    size_bytes: int
    language: str
    is_binary: bool = False
    ignored: bool = False
    sensitive: bool = False


@dataclass
class RepoScan:
    workspace: Path
    files: list[FileEntry] = field(default_factory=list)
    truncated: bool = False
    errors: list[str] = field(default_factory=list)

    def by_language(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entry in self.files:
            counts[entry.language] = counts.get(entry.language, 0) + 1
        return dict(sorted(counts.items(), key=lambda item: -item[1]))

    def extensions(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entry in self.files:
            ext = Path(entry.relative).suffix.lower() or "(none)"
            counts[ext] = counts.get(ext, 0) + 1
        return dict(sorted(counts.items(), key=lambda item: -item[1]))


def _looks_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            chunk = handle.read(4096)
    except OSError:
        return True
    if not chunk:
        return False
    if b"\x00" in chunk:
        return True
    # Control characters other than common whitespace suggest binary data.
    interesting = sum(1 for byte in chunk if byte < 9 or (13 < byte < 32))
    return interesting > max(1, len(chunk) // 100)


def default_gitignore_files(workspace: Path) -> list[Path]:
    """Return .gitignore files to load, root first."""
    found = [workspace / ".gitignore"]
    found.extend(
        sorted((workspace / ".git").glob("ignore/*")) if (workspace / ".git").is_dir() else []
    )
    return [path for path in found if path.is_file()]


def build_matcher(workspace: Path, options: ScanOptions) -> GitignoreMatcher:
    matcher = GitignoreMatcher()
    if options.respect_gitignore:
        for gitignore in default_gitignore_files(workspace):
            matcher.add_file(gitignore)
    return matcher


def iter_repo_files(workspace: Path, options: ScanOptions) -> Iterator[FileEntry]:
    matcher = build_matcher(workspace, options)
    workspace = workspace.resolve()
    for root, dirs, files in os.walk(workspace, followlinks=False):
        root_path = Path(root)
        relative_root = root_path.relative_to(workspace).as_posix()
        # Prune ignored and generated directories before descending.
        kept: list[str] = []
        for name in sorted(dirs):
            if name in SKIP_DIR_NAMES:
                continue
            if not options.include_hidden and name.startswith("."):
                continue
            rel = name if relative_root == "." else f"{relative_root}/{name}"
            if matcher.is_ignored(rel, is_directory=True):
                continue
            kept.append(name)
        dirs[:] = kept

        for name in sorted(files):
            if not options.include_hidden and name.startswith("."):
                continue
            if not options.include_locks and name in EXCLUDED_FILENAMES:
                continue
            if name in SKIP_DIR_NAMES:
                continue
            relative = name if relative_root == "." else f"{relative_root}/{name}"
            if matcher.is_ignored(relative, is_directory=False):
                continue
            absolute = root_path / name
            if absolute.is_symlink():
                # Symlinks can point outside the workspace; never follow them.
                continue
            try:
                size = absolute.stat().st_size
                if absolute.is_file() is False:
                    continue
            except OSError:
                continue
            if size > options.max_file_bytes:
                continue
            language = detect_language(absolute)
            is_binary = language == "text" and _looks_binary(absolute)
            if is_binary:
                language = "binary"
            yield FileEntry(
                relative=relative,
                absolute=absolute,
                size_bytes=size,
                language=language,
                is_binary=is_binary,
                sensitive=is_sensitive_path(absolute),
            )


def scan_repository(workspace: Path, options: ScanOptions | None = None) -> RepoScan:
    """Scan ``workspace`` and collect files that are safe to put in context."""
    options = options or ScanOptions()
    workspace = workspace.resolve()
    if not workspace.is_dir():
        raise ValueError(f"Not a directory: {workspace}")
    scan = RepoScan(workspace=workspace)
    for entry in iter_repo_files(workspace, options):
        if len(scan.files) >= options.max_entries:
            scan.truncated = True
            break
        scan.files.append(entry)
    return scan


def generate_tree(
    workspace: Path,
    max_entries: int = 200,
    max_depth: int = 3,
    options: ScanOptions | None = None,
) -> str:
    """Return an ASCII directory tree, skipping generated directories."""
    options = options or ScanOptions(max_entries=max_entries, max_depth=max_depth)
    options.max_depth = max_depth
    options.max_entries = max_entries
    workspace = workspace.resolve()
    matcher = build_matcher(workspace, options)
    lines: list[str] = []

    def walk(directory: Path, prefix: str, depth: int, out: list[str]) -> bool:
        if depth > max_depth:
            return False
        try:
            entries = sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return True
        dirs = [e for e in entries if e.is_dir() and not e.is_symlink()]
        files = [e for e in entries if e.is_file() and not e.is_symlink()]
        for name in [d.name for d in dirs if d.name not in SKIP_DIR_NAMES]:
            if not options.include_hidden and name.startswith("."):
                continue
            rel = (
                name
                if str(directory) == str(workspace)
                else str(directory.relative_to(workspace)) + "/" + name
            )
            if matcher.is_ignored(rel, is_directory=True):
                continue
            out.append(prefix + name + "/")
            if not walk(directory / name, prefix + "  ", depth + 1, out):
                return False
        for entry in files:
            if entry.name in SKIP_DIR_NAMES:
                continue
            if not options.include_hidden and entry.name.startswith("."):
                continue
            rel = (
                entry.name
                if str(directory) == str(workspace)
                else str(directory.relative_to(workspace)) + "/" + entry.name
            )
            if matcher.is_ignored(rel):
                continue
            if not options.include_locks and entry.name in EXCLUDED_FILENAMES:
                continue
            out.append(prefix + entry.name)
        return True

    walk(workspace, "", 0, lines)
    header = f"{workspace.name}/"
    return "\n".join([header, *lines[:max_entries]])


def detect_framework(workspace: Path) -> list[str]:
    """Detect common frameworks and package managers from manifest files."""
    workspace = workspace.resolve()
    detected: list[str] = []
    markers: list[tuple[Path, str]] = [
        (workspace / "package.json", "Node.js / npm"),
        (workspace / "pyproject.toml", "Python (pyproject)"),
        (workspace / "requirements.txt", "Python (requirements)"),
        (workspace / "Pipfile", "Python (Pipenv)"),
        (workspace / "poetry.lock", "Python (Poetry)"),
        (workspace / "Cargo.toml", "Rust"),
        (workspace / "go.mod", "Go"),
        (workspace / "pom.xml", "Java (Maven)"),
        (workspace / "build.gradle", "Java/Gradle"),
        (workspace / "composer.json", "PHP (Composer)"),
        (workspace / "Gemfile", "Ruby (Bundler)"),
        (workspace / "*.csproj", ".NET"),
    ]
    for pattern, label in markers:
        if "*" in pattern:
            if any(workspace.glob(pattern)):
                detected.append(label)
            continue
        if pattern.suffix:
            if pattern.exists():
                detected.append(label)
        else:
            if any(workspace.glob(pattern)):
                detected.append(label)
    manifests = [workspace / "package.json", workspace / "pyproject.toml"]
    for manifest in manifests:
        if not manifest.exists():
            continue
        try:
            text = manifest.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lowered = text.lower()
        framework_markers = {
            "react": "React",
            "next": "Next.js",
            "vue": "Vue",
            "svelte": "Svelte",
            "angular": "Angular",
            "express": "Express",
            "fastapi": "FastAPI",
            "django": "Django",
            "flask": "Flask",
            "pydantic": "Pydantic",
            "django rest": "Django REST",
            "spring": "Spring",
            ".net": ".NET",
        }
        for needle, label in framework_markers.items():
            if needle in lowered and label not in detected:
                detected.append(label)
    # de-duplicate while keeping order
    seen: set[str] = set()
    unique = [item for item in detected if not (item in seen or seen.add(item))]
    return unique[:12]


def detect_languages(workspace: Path, max_files: int = 400) -> dict[str, int]:
    """Language counts from the first files scanned, cheaply."""
    options = ScanOptions(max_entries=max_files, max_depth=6)
    counts: dict[str, int] = {}
    for entry in iter_repo_files(workspace.resolve(), options):
        counts[entry.language] = counts.get(entry.language, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: -item[1]))


def find_files(
    workspace: Path,
    patterns: Iterable[str],
    *,
    max_results: int = 100,
    respect_gitignore: bool = True,
) -> list[Path]:
    """Find files matching glob patterns relative to the workspace."""
    workspace = workspace.resolve()
    matcher = build_matcher(workspace, ScanOptions(respect_gitignore=respect_gitignore))
    found: list[Path] = []
    seen: set[Path] = set()
    for pattern in patterns:
        for path in workspace.glob(pattern):
            if not path.is_file() or path in seen:
                continue
            seen.add(path)
            relative = path.relative_to(workspace).as_posix()
            if matcher.is_ignored(relative):
                continue
            found.append(path)
            if len(found) >= max_results:
                return found
    return found


def text_files(workspace: Path, options: ScanOptions | None = None) -> list[Path]:
    """All non-binary text files, useful for search indexing."""
    options = options or ScanOptions()
    workspace = workspace.resolve()
    matcher = build_matcher(workspace, options)
    out: list[Path] = []
    for root, dirs, files in os.walk(workspace, followlinks=False):
        root_path = Path(root)
        relative_root = root_path.relative_to(workspace).as_posix()
        dirs[:] = [
            d
            for d in sorted(dirs)
            if d not in SKIP_DIR_NAMES and (options.include_hidden or not d.startswith("."))
        ]
        for name in sorted(files):
            if name in SKIP_DIR_NAMES or (not options.include_hidden and name.startswith(".")):
                continue
            if not options.include_locks and name in EXCLUDED_FILENAMES:
                continue
            relative = name if relative_root == "." else f"{relative_root}/{name}"
            if matcher.is_ignored(relative):
                continue
            path = root_path / name
            if path.is_symlink():
                continue
            try:
                if path.stat().st_size > options.max_file_bytes:
                    continue
            except OSError:
                continue
            if detect_language(path) == "binary":
                continue
            out.append(path)
    return out
