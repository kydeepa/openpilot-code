"""list_files, read_file, search_code, write_file and apply_patch."""

from __future__ import annotations

import difflib
import os
import re
from pathlib import Path
from typing import Any

from local_agent.repo.language import detect_language
from local_agent.repo.scanner import SKIP_DIR_NAMES, ScanOptions, text_files
from local_agent.security.policy import is_sensitive_path
from local_agent.tools.base import Tool
from local_agent.types import ToolCallStatus, ToolResult
from local_agent.utils.paths import relative_to_workspace
from local_agent.utils.text import truncate

MAX_DIFF_CHARS = 40_000


class ListFilesTool(Tool):
    name = "list_files"
    description = (
        "List files in the workspace. Use '.' for the root, or a subdirectory path. "
        "Generated folders such as node_modules, .git and build are skipped by default."
    )
    permission = "read"
    input_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Directory to list, relative to workspace.",
                "default": ".",
            },
            "pattern": {
                "type": "string",
                "description": "Optional glob to filter entries, e.g. '*.py'.",
            },
            "recursive": {
                "type": "boolean",
                "description": "List subdirectories too.",
                "default": False,
            },
            "max_results": {
                "type": "integer",
                "minimum": 1,
                "maximum": 500,
                "default": 200,
            },
        },
        "required": [],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        path = args.get("path") or "."
        if not isinstance(path, str):
            raise ValueError("path must be a string")
        if args.get("pattern") is not None and not isinstance(args["pattern"], str):
            raise ValueError("pattern must be a string")
        if not isinstance(args.get("recursive", False), bool):
            raise ValueError("recursive must be a boolean")
        args["max_results"] = (
            min(
                self.require_int(args, "max_results", minimum=1, maximum=500),
                self.context.max_list_entries,
            )
            if "max_results" in args
            else min(200, self.context.max_list_entries)
        )
        args["path"] = path
        args["pattern"] = args.get("pattern")
        args["recursive"] = bool(args.get("recursive", False))
        return args

    def check(self, args: dict[str, Any]) -> Any:
        from local_agent.security.policy import PolicyDecision

        try:
            path = self.context.policy.resolve(self.context.workspace, args["path"])
        except Exception as exc:
            return PolicyDecision(False, str(exc))
        if not path.is_dir():
            return PolicyDecision(False, f"not a directory: {args['path']}")
        return self.context.policy.check_read("list_files", args["path"])

    async def execute(self, args: dict[str, Any]) -> ToolResult:
        workspace = self.context.workspace
        root = self.context.policy.resolve(workspace, args["path"])
        pattern = args.get("pattern") or "*"
        recursive: bool = args.get("recursive", False)
        max_results: int = args.get("max_results", 200)
        options = ScanOptions(max_entries=1000)
        # matcher is used to honour .gitignore
        from local_agent.repo.scanner import build_matcher

        matcher = build_matcher(workspace, options)
        matches: list[str] = []
        if recursive:
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dirnames[:] = sorted(
                    d for d in dirnames if d not in SKIP_DIR_NAMES and not d.startswith(".")
                )
                for name in sorted(filenames):
                    if name.startswith(".") and pattern == "*":
                        continue
                    if not fnmatch_name(name, pattern):
                        continue
                    path = Path(dirpath) / name
                    if path.is_symlink() or is_sensitive_path(path):
                        continue
                    rel_ws = relative_to_workspace(workspace, path)
                    if matcher.is_ignored(rel_ws):
                        continue
                    matches.append(rel_ws)
                    if len(matches) > max_results:
                        break
                if len(matches) > max_results:
                    break
        else:
            for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                if entry.is_symlink():
                    continue
                if entry.name in SKIP_DIR_NAMES and entry.is_dir():
                    continue
                if entry.is_dir():
                    relative = relative_to_workspace(workspace, entry)
                    if is_sensitive_path(entry) or matcher.is_ignored(relative, is_directory=True):
                        continue
                    matches.append(entry.name + "/")
                    if len(matches) > max_results:
                        break
                    continue
                if is_sensitive_path(entry):
                    continue
                if not fnmatch_name(entry.name, pattern):
                    continue
                matches.append(relative_to_workspace(workspace, entry))
                if len(matches) > max_results:
                    break
        truncated = len(matches) > max_results
        shown = matches[:max_results]
        lines = [
            f"At least {len(matches)} matching entries under {args['path']}"
            if truncated
            else f"{len(matches)} matching entries under {args['path']}"
            if matches
            else f"No matches under {args['path']}"
        ]
        for item in shown:
            if item.endswith("/"):
                lines.append(item)
                continue
            p = workspace / item
            try:
                size = p.stat().st_size if p.is_file() else 0
                lines.append(f"{item}" + (f"  ({size} bytes)" if p.is_file() else "/"))
            except OSError:
                lines.append(item)
        if truncated:
            lines.append(f"... more entries omitted (limit: {max_results})")
        return self.ok("\n".join(lines), {"count": len(shown), "truncated": truncated})


def fnmatch_name(name: str, pattern: str) -> bool:
    import fnmatch

    return fnmatch.fnmatch(name, pattern)


class ReadFileTool(Tool):
    name = "read_file"
    description = (
        "Read a text file inside the workspace. Sensitive files such as .env or "
        "private keys are refused. Returns up to 20000 characters by default."
    )
    permission = "read"
    input_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "File path relative to the workspace.",
            },
            "max_chars": {
                "type": "integer",
                "minimum": 100,
                "maximum": 50_000,
                "default": 20_000,
            },
        },
        "required": ["path"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        args["path"] = self.require_string(args, "path")
        if "max_chars" in args:
            args["max_chars"] = self.require_int(args, "max_chars", minimum=100, maximum=50_000)
        else:
            args["max_chars"] = 20_000
        return args

    def check(self, args: dict[str, Any]) -> Any:

        decision = self.context.policy.check_read("read_file", args["path"])
        return decision

    async def execute(self, args: dict[str, Any]) -> ToolResult:
        path, text = self.read_text(args["path"])
        if len(text) > args["max_chars"]:
            text, was_truncated = truncate(text, args["max_chars"])
            note = f"\n\n[truncated to {args['max_chars']} characters; file is larger]"
        else:
            note = ""
        language = detect_language(path)
        header = f"File: {args['path']} ({path.stat().st_size} bytes, {language})\n"
        return self.ok(header + text + note, {"path": args["path"], "bytes": path.stat().st_size})


class SearchCodeTool(Tool):
    name = "search_code"
    description = (
        "Search file contents with a regular expression or plain text. Returns "
        "matching file:line and a snippet. Skips generated and sensitive files."
    )
    permission = "read"
    input_schema = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Text or regular expression to search for.",
            },
            "is_regex": {"type": "boolean", "default": False},
            "path": {
                "type": "string",
                "default": ".",
                "description": "Directory or file to search.",
            },
            "max_results": {
                "type": "integer",
                "minimum": 1,
                "maximum": 200,
                "default": 50,
            },
            "case_sensitive": {"type": "boolean", "default": False},
        },
        "required": ["query"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        args["query"] = self.require_string(args, "query", max_length=500)
        if "is_regex" not in args:
            args["is_regex"] = False
        elif not isinstance(args["is_regex"], bool):
            raise ValueError("is_regex must be a boolean")
        args["path"] = args.get("path") or "."
        if not isinstance(args["path"], str):
            raise ValueError("path must be a string")
        if "max_results" in args:
            args["max_results"] = min(
                self.require_int(args, "max_results", minimum=1, maximum=200),
                self.context.max_search_results,
            )
        else:
            args["max_results"] = min(50, self.context.max_search_results)
        if "case_sensitive" not in args:
            args["case_sensitive"] = False
        elif not isinstance(args["case_sensitive"], bool):
            raise ValueError("case_sensitive must be a boolean")
        if args["is_regex"]:
            try:
                re.compile(args["query"])
            except re.error as exc:
                raise ValueError(f"Invalid regular expression: {exc}") from exc
        return args

    def check(self, args: dict[str, Any]) -> Any:
        try:
            path = self.context.policy.resolve(self.context.workspace, args["path"])
        except Exception as exc:
            from local_agent.security.policy import PolicyDecision

            return PolicyDecision(False, str(exc))
        if not path.exists():
            from local_agent.security.policy import PolicyDecision

            return PolicyDecision(False, f"path not found: {args['path']}")
        return self.context.policy.check_read("search_code", args["path"])

    async def execute(self, args: dict[str, Any]) -> ToolResult:
        root = self.context.policy.resolve(self.context.workspace, args["path"])
        flags = 0 if args["case_sensitive"] else re.IGNORECASE
        pattern = re.compile(args["query"] if args["is_regex"] else re.escape(args["query"]), flags)
        if root.is_file():
            paths = [root]
        else:
            paths = [
                path
                for path in text_files(self.context.workspace, ScanOptions(max_entries=1000))
                if path.is_relative_to(root)
            ]
        results: list[str] = []
        files_hit = 0
        limit = args["max_results"]
        for path in paths:
            if len(results) >= limit:
                break
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                if path.stat().st_size > self.context.max_file_bytes:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except (OSError, UnicodeError):
                continue
            matches = 0
            for number, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    relative = relative_to_workspace(self.context.workspace, path)
                    snippet = line.strip()[:200]
                    results.append(f"{relative}:{number}: {snippet}")
                    matches += 1
                    if len(results) >= limit:
                        break
            if matches:
                files_hit += 1
        header = (
            f"Search {args['query']!r} in {args['path']} "
            f"({'regex' if args['is_regex'] else 'literal'}): "
            f"{len(results)} matches in {files_hit} file(s)"
        )
        output = header + ("\n" + "\n".join(results) if results else "\nNo matches.")
        output, _ = truncate(output, self.context.max_search_chars)
        return self.ok(output, {"matches": len(results), "files": files_hit})


class WriteFileTool(Tool):
    name = "write_file"
    description = (
        "Create or fully replace a text file. Requires approval. Writes are "
        "atomic and a backup is kept so the session can roll back."
    )
    permission = "edit"
    input_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "File path relative to the workspace.",
            },
            "content": {"type": "string", "description": "Full new file content."},
            "overwrite": {
                "type": "boolean",
                "default": False,
                "description": "Allow replacing an existing file.",
            },
        },
        "required": ["path", "content"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        args["path"] = self.require_string(args, "path")
        content = args.get("content")
        if not isinstance(content, str):
            raise ValueError("content must be a string")
        if len(content.encode("utf-8")) > self.context.max_file_bytes:
            raise ValueError(f"content exceeds {self.context.max_file_bytes} bytes")
        if "overwrite" not in args:
            args["overwrite"] = False
        elif not isinstance(args["overwrite"], bool):
            raise ValueError("overwrite must be a boolean")
        return args

    def check(self, args: dict[str, Any]) -> Any:
        from local_agent.security.policy import PolicyDecision

        try:
            target = self.context.policy.resolve(self.context.workspace, args["path"])
        except Exception as exc:
            return PolicyDecision(False, str(exc))
        if target.exists() and not args.get("overwrite"):
            return PolicyDecision(False, "file exists; set overwrite=true to replace it")
        decision = self.context.policy.check_write("write_file", args["path"])
        if not decision.allowed:
            return decision
        return decision

    async def execute(self, args: dict[str, Any]) -> ToolResult:

        workspace = self.context.workspace
        path = self.context.policy.resolve(workspace, args["path"])
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return ToolResult(status=ToolCallStatus.FAILED, error=f"Cannot create directory: {exc}")
        if path.exists() and path.is_dir():
            return ToolResult(status=ToolCallStatus.FAILED, error=f"{args['path']} is a directory")
        previous = None
        if path.exists():
            try:
                previous = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                previous = None
        # Atomic write: write next to the target, then replace.
        tmp = path.with_name(path.name + ".local-agent-tmp")
        try:
            tmp.write_text(args["content"], encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return ToolResult(
                status=ToolCallStatus.FAILED,
                error=f"Cannot write {args['path']}: {exc}",
            )
        # Keep the previous content so a later rollback can restore it.
        if self.context.store is not None:
            try:
                self.context.store.save_backup(str(workspace), args["path"], previous)
            except Exception:
                pass
        diff = "\n".join(
            difflib.unified_diff(
                (previous or "").splitlines(keepends=True),
                args["content"].splitlines(keepends=True),
                fromfile=f"a/{args['path']}",
                tofile=f"b/{args['path']}",
            )
        )
        summary = (
            f"Updated {args['path']} ({len(previous or '')} -> {len(args['content'])} characters)"
            if previous is not None
            else f"Created {args['path']} ({len(args['content'])} characters)"
        )
        return self.ok(
            summary + ("\n\n" + diff[-MAX_DIFF_CHARS:] if diff else ""),
            {"path": args["path"], "diff": diff},
        )


class ApplyPatchTool(Tool):
    name = "apply_patch"
    description = (
        "Apply a unified diff to files inside the workspace. Requires approval. "
        "Patch hunks must apply cleanly; nothing is written on failure."
    )
    permission = "edit"
    input_schema = {
        "type": "object",
        "properties": {
            "patch": {
                "type": "string",
                "description": "Unified diff text with ---/+++ and @@ hunks.",
            },
            "dry_run": {"type": "boolean", "default": False},
        },
        "required": ["patch"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        args["patch"] = self.require_string(args, "patch", max_length=400_000)
        if "dry_run" not in args:
            args["dry_run"] = False
        elif not isinstance(args["dry_run"], bool):
            raise ValueError("dry_run must be a boolean")
        return args

    def check(self, args: dict[str, Any]) -> Any:
        from local_agent.security.policy import PolicyDecision

        targets = patch_targets(args["patch"])
        if not targets:
            return PolicyDecision(False, "patch contains no file headers")
        for target in targets:
            decision = self.context.policy.check_write("apply_patch", target)
            if not decision.allowed:
                return decision
        return PolicyDecision(True)

    async def execute(self, args: dict[str, Any]) -> ToolResult:
        patch = args["patch"]
        edits, error = parse_patch(patch)
        if error:
            return ToolResult(status=ToolCallStatus.FAILED, error=error)
        if not edits:
            return ToolResult(status=ToolCallStatus.FAILED, error="Patch contained no valid hunks")
        applied: list[str] = []
        failures: list[str] = []
        pending: list[tuple[Path, str]] = []
        originals: dict[Path, str | None] = {}
        diffs: list[str] = []
        for edit in edits:
            path = self.context.policy.resolve(self.context.workspace, edit["path"])
            existed = path.exists()
            original = path.read_text(encoding="utf-8", errors="replace") if existed else ""
            new_text, err = apply_hunks(original, edit["hunks"])
            if err:
                failures.append(f"{edit['path']}: {err}")
                continue
            pending.append((path, new_text))
            originals[path] = original if existed else None
            applied.append(edit["path"])
            diffs.append(
                "\n".join(
                    difflib.unified_diff(
                        original.splitlines(keepends=True),
                        new_text.splitlines(keepends=True),
                        fromfile=f"a/{edit['path']}",
                        tofile=f"b/{edit['path']}",
                    )
                )
            )
        if failures:
            # All-or-nothing: check every file before writing anything.
            return ToolResult(
                status=ToolCallStatus.FAILED,
                output="Patch not applied (no partial writes kept).\n" + "\n".join(failures),
                error="Patch did not apply cleanly",
            )
        diff_text = "\n".join(part for part in diffs if part)
        if not args["dry_run"]:
            written: list[Path] = []
            try:
                for path, new_text in pending:
                    if self.context.store is not None:
                        try:
                            self.context.store.save_backup(
                                str(self.context.workspace),
                                relative_to_workspace(self.context.workspace, path),
                                originals[path],
                            )
                        except Exception:
                            pass
                    tmp = path.with_name(path.name + ".local-agent-tmp")
                    try:
                        tmp.write_text(new_text, encoding="utf-8")
                        os.replace(tmp, path)
                    except OSError:
                        try:
                            tmp.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                    written.append(path)
            except OSError as exc:
                # Multi-file rollback: restore every file written so far.
                restored: list[str] = []
                for path in reversed(written):
                    original = originals.get(path)
                    try:
                        if original is None:
                            path.unlink(missing_ok=True)
                        else:
                            tmp = path.with_name(path.name + ".local-agent-tmp")
                            tmp.write_text(original, encoding="utf-8")
                            os.replace(tmp, path)
                        restored.append(relative_to_workspace(self.context.workspace, path))
                    except OSError:
                        pass
                return ToolResult(
                    status=ToolCallStatus.FAILED,
                    output=(
                        "Patch write failed and was rolled back. "
                        f"Restored: {', '.join(restored) or 'none'}."
                    ),
                    error=f"Patch write failed: {exc}",
                )
        summary = f"Applied patch to {len(applied)} file(s): {', '.join(applied)}"
        if args["dry_run"]:
            summary += " (dry run: no files changed)"
        if diff_text:
            summary += "\n\n" + diff_text[-MAX_DIFF_CHARS:]
        return self.ok(
            summary,
            {
                "files": applied,
                "diff": diff_text,
                "dry_run": bool(args["dry_run"]),
            },
        )


def patch_targets(patch: str) -> list[str]:
    """Extract file paths from a unified diff header."""
    targets: list[str] = []
    for line in patch.splitlines():
        if line.startswith("+++ "):
            raw = line[4:].strip()
            if raw.startswith("b/"):
                raw = raw[2:]
            if raw and raw != "/dev/null":
                targets.append(raw)
    return targets


def parse_patch(patch: str) -> tuple[list[dict[str, Any]], str | None]:
    """Parse a unified diff into per-file hunks.

    Returns (edits, error). A malformed patch yields an error string.
    """
    edits: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    hunks: list[list[str]] = []
    pending_hunk: list[str] | None = None
    saw_minus_header = False

    def flush_hunk() -> None:
        nonlocal pending_hunk
        if pending_hunk is not None:
            hunks.append(pending_hunk)
            pending_hunk = None

    for line in patch.splitlines(keepends=True):
        if line.startswith("--- "):
            saw_minus_header = True
            continue
        if line.startswith("+++ ") and saw_minus_header:
            saw_minus_header = False
            flush_hunk()
            if current is not None:
                current["hunks"] = hunks
                edits.append(current)
            raw = line[4:].strip()
            if raw.startswith("b/"):
                raw = raw[2:]
            if raw == "/dev/null":
                return (
                    [],
                    "Patch tries to create from /dev/null; use write_file instead",
                )
            current = {"path": raw, "hunks": []}
            hunks = []
            continue
        saw_minus_header = False
        if current is None:
            continue
        if line.startswith("@@"):
            flush_hunk()
            pending_hunk = [line]
        elif pending_hunk is not None:
            if line.startswith(("+", "-", " ", "\\")) or line.strip() == "":
                pending_hunk.append(line)
            else:
                flush_hunk()
    flush_hunk()
    if current is not None:
        current["hunks"] = hunks
        edits.append(current)
    if not edits:
        return [], "No file headers (+++ b/...) found in patch"
    return edits, None


def apply_hunks(original: str, hunks: list[list[str]]) -> tuple[str, str | None]:
    """Apply parsed hunks to original text, returning (new_text, error)."""
    lines = original.splitlines(keepends=True)
    # Work from the end so earlier line numbers stay valid.
    for hunk in reversed(hunks):
        if not hunk:
            continue
        header = hunk[0]
        match = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", header)
        if not match:
            return "", f"Bad hunk header: {header.strip()}"
        start = int(match.group(1))
        old_count = int(match.group(2)) if match.group(2) is not None else 1
        body = hunk[1:]
        if not body and old_count == 0:
            # Pure insertion at the start position.
            rebuilt: list[str] = []
            for line in body:
                if line[:1] == "+":
                    rebuilt.append(line[1:])
            lines[max(0, start - 1) : max(0, start - 1)] = rebuilt
            continue
        # Only context and removed lines exist in the old file.
        old_lines = [line[1:] for line in body if line[:1] in (" ", "-")]
        if len(old_lines) != old_count:
            return "", f"Hunk expects {old_count} old lines, got {len(old_lines)}"
        # Find the target position, tolerating a small offset.
        start_index = max(0, start - 1)
        if lines[start_index : start_index + len(old_lines)] != old_lines:
            # Try to locate the block elsewhere.
            found = None
            for index in range(max(0, start_index - 3), min(len(lines), start_index + 4)):
                if lines[index : index + len(old_lines)] == old_lines:
                    found = index
                    break
            if found is None:
                return "", f"Hunk context does not match at line {start}"
            start_index = found
        # Context and additions are kept; '-' lines are dropped.
        # Reconstruct precisely: context and removals disappear, additions stay.
        rebuilt: list[str] = []
        for line in body:
            tag = line[:1]
            if tag == "+":
                rebuilt.append(line[1:])
            elif tag == " ":
                rebuilt.append(line[1:])
            elif tag == "\\":
                continue
            # '-' lines are dropped
        lines[start_index : start_index + len(old_lines)] = rebuilt
    return "".join(lines), None
