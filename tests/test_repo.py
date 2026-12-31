"""Repository scanning, gitignore matching and test detection."""

from __future__ import annotations

from pathlib import Path

from local_agent.repo.gitignore import GitignoreMatcher
from local_agent.repo.scanner import ScanOptions, generate_tree, scan_repository
from local_agent.security.policy import is_sensitive_path
from local_agent.tools.tests_tool import detect_tests


def test_scan_skips_generated_and_ignored(workspace: Path):
    scan = scan_repository(workspace)
    names = {entry.relative for entry in scan.files}
    assert "app.py" in names
    assert "tests/test_app.py" in names
    assert "ignored.txt" not in names
    assert not any(name.startswith("node_modules/") for name in names)
    assert not any(name.startswith(".git/") for name in names)


def test_scan_marks_sensitive_when_hidden_included(workspace: Path):
    scan = scan_repository(workspace, ScanOptions(include_hidden=True))
    entries = {entry.relative: entry for entry in scan.files}
    assert ".env" in entries
    assert entries[".env"].sensitive is True
    assert is_sensitive_path(workspace / ".env") is True


def test_generate_tree(workspace: Path):
    tree = generate_tree(workspace)
    assert "app.py" in tree
    assert "tests/" in tree
    assert "node_modules" not in tree


def test_gitignore_matcher(tmp_path: Path):
    gitignore = tmp_path / ".gitignore"
    gitignore.write_text("*.log\n!keep.log\nbuild/\n", encoding="utf-8")
    matcher = GitignoreMatcher()
    matcher.add_file(gitignore)
    assert matcher.is_ignored("debug.log") is True
    assert matcher.is_ignored("keep.log") is False
    assert matcher.is_ignored("app.py") is False
    assert matcher.is_ignored("build", is_directory=True) is True


def test_detect_tests_pytest(workspace: Path):
    plan = detect_tests(workspace)
    assert plan is not None
    assert plan.framework == "pytest"
    assert plan.command[1:] == ["-m", "pytest"]


def test_detect_tests_none(tmp_path: Path):
    (tmp_path / "README.md").write_text("no tests\n", encoding="utf-8")
    assert detect_tests(tmp_path) is None
