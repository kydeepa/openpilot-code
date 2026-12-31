"""Central permission and policy engine.

All file and command tools go through :class:`PolicyEngine`. Nothing a model
produces is executed without passing through it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from local_agent.security.exceptions import PermissionDenied, WorkspaceError
from local_agent.types import PermissionLevel
from local_agent.utils.paths import resolve_inside
from local_agent.utils.text import redact_secrets

#: Files that contain secrets or personal data. They are excluded from
#: reading, listing and any write, and their names are never sent to a model.
SENSITIVE_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        ".env.development",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        ".npmrc",
        ".pypirc",
        ".netrc",
        "credentials",
        "credentials.json",
        "service-account.json",
        "secrets.json",
        "secrets.yml",
        "secrets.yaml",
        "passwd",
        "shadow",
        "authorized_keys",
        ".git-credentials",
        ".gitconfig",
    }
)

#: Suffixes that indicate secrets or private keys.
SENSITIVE_SUFFIXES: tuple[str, ...] = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".kdbx",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".mdb",
)

#: Directory names that never enter model context.
EXCLUDED_DIRECTORIES: frozenset[str] = frozenset(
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
        "bin",
        "obj",
        "Pods",
        "DerivedData",
    }
)

#: Files excluded even when they sit directly in the workspace root.
EXCLUDED_FILENAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "Cargo.lock",
        "composer.lock",
        "uv.lock",
    }
)

#: Files never executed or submitted to a model, whatever else they look like.
BLOCKED_SUFFIXES: tuple[str, ...] = (
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".bat",
    ".cmd",
    ".ps1",
    ".psm1",
    ".scr",
    ".com",
    ".msi",
    ".jar",
)

#: Words that hint at secrets. They only count for data-like files, so a
#: source file such as ``token.py`` stays readable.
SENSITIVE_HINTS: tuple[str, ...] = (
    "secret",
    "credential",
    "token",
    "passwd",
    "password",
    "private_key",
    "apikey",
    "api_key",
    "access_key",
)

_DATA_SUFFIXES: frozenset[str] = frozenset(
    {
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".txt",
        ".xml",
        ".properties",
        ".env",
    }
)


@dataclass
class PolicyDecision:
    """Outcome of one policy check."""

    allowed: bool
    reason: str = ""
    level: PermissionLevel | None = None


@dataclass
class AuditEntry:
    """One recorded policy decision."""

    ts: str
    tool: str
    action: str
    allowed: bool
    reason: str = ""
    path: str | None = None
    level: str | None = None


def is_sensitive_path(path: str | Path) -> bool:
    """Return True for files that carry secrets or private keys."""
    p = Path(path)
    name = p.name.lower()
    if name in SENSITIVE_FILENAMES:
        return True
    if name == ".env" or name.startswith(".env."):
        return True
    if name.startswith(("secrets.", "credentials.")):
        return True
    if p.suffix.lower() in SENSITIVE_SUFFIXES:
        return True
    if any(part.lower() in {".ssh", ".aws", ".gnupg"} for part in p.parts):
        return True
    if name == "id_rsa" or name.startswith("id_rsa"):
        return True
    if p.suffix.lower() in _DATA_SUFFIXES and any(hint in name for hint in SENSITIVE_HINTS):
        return True
    return False


def _is_inside(root: Path, node: Path) -> bool:
    try:
        node.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _has_excluded_component(path: Path, workspace: Path) -> bool:
    try:
        relative = path.resolve().relative_to(workspace.resolve())
    except (ValueError, OSError):
        return True
    for part in relative.parts:
        if part in EXCLUDED_DIRECTORIES:
            return True
    return False


@dataclass
class PolicyEngine:
    """Evaluates every tool action against workspace and permission rules.

    :param workspace: Root the agent may touch.
    :param write_requires_approval: If true, writes need an approval callback.
    :param execute_requires_approval: If true, commands need an approval callback.
    :param destructive_requires_confirmation: If true, destructive commands need
        a separate confirmation.
    :param approval_callback: Called with (tool, path_or_command) to ask a user.
    :param confirmation_callback: Same, but for destructive actions.
    :param allowed_commands: Optional allowlist of command names. Empty means
        any command that is not blocked is allowed (after approval).
    :param denied_commands: Extra command names that are always refused.
    :param audit: Optional list to append decisions to.
    """

    workspace: Path
    write_requires_approval: bool = True
    execute_requires_approval: bool = True
    destructive_requires_confirmation: bool = True
    approval_callback: Callable[[str, str], bool] | None = None
    confirmation_callback: Callable[[str, str], bool] | None = None
    allowed_commands: list[str] = field(default_factory=list)
    denied_commands: list[str] = field(default_factory=list)
    audit: list[AuditEntry] = field(default_factory=list)
    denied_count: int = 0

    # ------------------------------------------------------------------ audit

    def record(
        self,
        tool: str,
        action: str,
        allowed: bool,
        reason: str = "",
        path: str | None = None,
        level: PermissionLevel | None = None,
    ) -> None:
        self.audit.append(
            AuditEntry(
                ts=datetime.now(UTC).isoformat(),
                tool=tool,
                action=redact_secrets(action),
                allowed=allowed,
                reason=redact_secrets(reason),
                path=redact_secrets(path) if path else path,
                level=level.value if level else None,
            )
        )
        if not allowed:
            self.denied_count += 1

    def deny(
        self,
        tool: str,
        action: str,
        reason: str,
        path: str | None = None,
        level: PermissionLevel | None = None,
    ) -> PermissionDenied:
        self.record(tool, action, allowed=False, reason=reason, path=path, level=level)
        return PermissionDenied(f"{tool}: {reason}")

    # ----------------------------------------------------------------- helpers

    def _ask(self, callback: Callable[[str, str], bool] | None, tool: str, detail: str) -> bool:
        if callback is None:
            return False
        try:
            return bool(callback(tool, detail))
        except Exception:  # a broken prompt must not grant access
            return False

    def resolve(self, workspace: Path, relative: str | Path) -> Path:
        """Resolve and validate a path inside the workspace."""
        try:
            return resolve_inside(workspace, relative)
        except WorkspaceError as exc:
            raise WorkspaceError(str(exc)) from exc

    # ---------------------------------------------------------------- policy

    def check_read(self, tool: str, path: str | Path) -> PolicyDecision:
        """Reading a file is allowed unless it is sensitive or outside the root."""
        try:
            resolved = self.resolve(self.workspace, path)
        except WorkspaceError as exc:
            return PolicyDecision(False, str(exc))
        if is_sensitive_path(resolved):
            return PolicyDecision(
                False, f"{resolved.name} looks sensitive; it is never sent to a model."
            )
        if _has_excluded_component(resolved, self.workspace):
            return PolicyDecision(False, f"path is in an excluded directory: {resolved}")
        return PolicyDecision(True)

    def check_read_text(self, tool: str, content: str) -> PolicyDecision:
        from local_agent.utils.text import contains_secret

        if contains_secret(content) and any(
            hint in content.lower() for hint in ("aws_access_key_id", "private key", "-----begin")
        ):
            return PolicyDecision(False, "content appears to hold credentials")
        return PolicyDecision(True)

    def check_write(self, tool: str, path: str | Path) -> PolicyDecision:
        """Writes need an approval callback when enabled."""
        try:
            resolved = self.resolve(self.workspace, path)
        except WorkspaceError as exc:
            return PolicyDecision(False, str(exc))
        if is_sensitive_path(resolved):
            return PolicyDecision(False, "refusing to modify a sensitive file")
        if _has_excluded_component(resolved, self.workspace):
            return PolicyDecision(False, "refusing to write into an excluded directory")
        if not resolved.exists():
            parent = resolved.parent
            if not parent.exists() or not _is_inside(self.workspace, parent):
                return PolicyDecision(False, "parent directory does not exist")
        if self.write_requires_approval:
            ok = self._ask(self.approval_callback, tool, str(resolved))
            if not ok:
                return PolicyDecision(False, "user denied approval to modify this file")
        return PolicyDecision(True, level=PermissionLevel.EDIT)

    def check_delete(self, tool: str, path: str | Path) -> PolicyDecision:
        try:
            resolved = self.resolve(self.workspace, path)
        except WorkspaceError as exc:
            return PolicyDecision(False, str(exc))
        if is_sensitive_path(resolved):
            return PolicyDecision(False, "refusing to delete a sensitive file")
        if _has_excluded_component(resolved, self.workspace):
            return PolicyDecision(False, "refusing to delete inside an excluded directory")
        if self.destructive_requires_confirmation:
            ok = self._ask(
                self.confirmation_callback,
                tool,
                f"Delete {resolved}? This cannot be undone by the agent.",
            )
            if not ok:
                return PolicyDecision(False, "user did not confirm deletion")
        return PolicyDecision(True, level=PermissionLevel.DESTRUCTIVE)

    # ---------------------------------------------------------------- commands

    #: Commands that are never allowed, even with explicit approval.
    BLOCKED_COMMANDS: frozenset[str] = frozenset(
        {
            "rm",
            "rmdir",
            "del",
            "erase",
            "format",
            "mkfs",
            "dd",
            "shred",
            "wipefs",
            "sudo",
            "su",
            "doas",
            "chmod",
            "chown",
            "chattr",
            "kill",
            "pkill",
            "killall",
            "curl",
            "wget",
            "nc",
            "netcat",
            "ncat",
            "telnet",
            "ssh",
            "scp",
            "sftp",
            "rsync",
            "git",
        }
    )

    #: Explicitly launching a command interpreter bypasses the no-shell
    #: contract even when ``create_subprocess_exec`` itself uses shell=False.
    SHELL_COMMANDS: frozenset[str] = frozenset(
        {"cmd", "powershell", "pwsh", "sh", "bash", "zsh", "fish", "csh", "tcsh"}
    )

    #: Commands that destroy the current repository state.
    DESTRUCTIVE_COMMANDS: frozenset[str] = frozenset(
        {"git"}  # handled by dedicated git tools; kept out of run_command
    )

    def _first_word(self, argv: Sequence[str]) -> str:
        """Return the normalized program name of ``argv``."""
        for token in argv:
            token = token.strip()
            if not token or token.startswith("-"):
                continue
            # Windows-style switches such as /s are not programs.
            if token.startswith("/") and "/" not in token[1:]:
                continue
            name = Path(token).name.lower()
            if name.endswith(".exe"):
                name = name[:-4]
            return name
        return ""

    def check_command(
        self,
        tool: str,
        argv: Sequence[str],
        *,
        shell: bool = False,
    ) -> PolicyDecision:
        if shell:
            return PolicyDecision(False, "shell execution is disabled; pass an argument list only")
        if not argv:
            return PolicyDecision(False, "no command was given")
        program = self._first_word(argv)
        if not program:
            return PolicyDecision(False, "no executable name was found in the command")
        extra_denied = {name.lower() for name in self.denied_commands}
        allowed = {name.lower() for name in self.allowed_commands}
        if program in self.BLOCKED_COMMANDS or program in self.DESTRUCTIVE_COMMANDS:
            return PolicyDecision(False, f"'{program}' is blocked by policy")
        if program in self.SHELL_COMMANDS:
            return PolicyDecision(False, f"'{program}' is a command shell and is blocked by policy")
        if program in extra_denied:
            return PolicyDecision(False, f"'{program}' is denied by configuration")
        if allowed and program not in allowed:
            return PolicyDecision(
                False,
                f"'{program}' is not in allowed_commands: {', '.join(sorted(allowed))}",
            )
        joined = " ".join(argv).lower()
        for needle in (
            "> /dev/",
            ">/dev/",
            "rm -rf",
            "rm -fr",
            "del /f",
            "rmdir /s",
            "git push",
            "git reset",
            "git checkout --",
            "git clean",
            "sudo ",
            "chmod +x",
            "curl http",
            "wget http",
            "| sh",
            "| bash",
        ):
            if needle in joined:
                return PolicyDecision(False, f"command contains a blocked pattern: {needle!r}")
        if self.execute_requires_approval:
            ok = self._ask(self.approval_callback, tool, " ".join(argv))
            if not ok:
                return PolicyDecision(False, "user denied approval to run this command")
        return PolicyDecision(True, level=PermissionLevel.EXECUTE)

    def check_git(self, tool: str, argv: Sequence[str]) -> PolicyDecision:
        """Consequential git actions are always blocked here."""
        blocked_subcommands = {
            "commit",
            "push",
            "reset",
            "checkout",
            "clean",
            "merge",
            "rebase",
            "rm",
            "mv",
            "restore",
        }
        if len(argv) > 1 and argv[1] in blocked_subcommands:
            return PolicyDecision(False, f"{tool}: automatic '{argv[1]}' is forbidden")
        if len(argv) > 1 and argv[1] == "branch":
            if any(flag in argv for flag in ("-d", "-D", "-m", "-M", "--delete")):
                return PolicyDecision(False, f"{tool}: changing branches is forbidden")
        if len(argv) > 1 and argv[1] == "stash":
            if len(argv) > 2 and argv[2] in {"drop", "clear"}:
                return PolicyDecision(False, f"{tool}: git stash {argv[2]} is forbidden")
        if self.execute_requires_approval:
            ok = self._ask(self.approval_callback, tool, " ".join(argv))
            if not ok:
                return PolicyDecision(False, "user denied approval for this git action")
        return PolicyDecision(True, level=PermissionLevel.READ)

    # ---------------------------------------------------------------- errors

    def denied_message(self, decision: PolicyDecision) -> str:
        return decision.reason or "action denied by policy"
