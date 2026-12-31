# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Security

- Bound retained subprocess output while continuing to drain command, test and
  Git output streams, preventing noisy child processes from buffering unlimited
  output in memory.
- Blocked direct launches of command interpreters, which otherwise could run
  shell syntax despite subprocess shell mode being disabled.
- Enforced the configured file-list and search result limits and applied the
  configured pytest arguments.
- Capped streamed model output and documented the unavailable live-model and
  cross-platform verification.

## [0.1.0] - 2026-12-29

First public release.

### Added

- Local-first CLI agent for Ollama models with nine tools: `list_files`,
  `read_file`, `search_code`, `write_file`, `apply_patch`, `run_command`,
  `run_tests`, `git_status`, `git_diff`.
- Provider tool calling for Ollama, with streaming tool-call support and a
  strict JSON fallback parser.
- Policy engine with four permission levels (READ, EDIT, EXECUTE, DESTRUCTIVE),
  workspace boundary checks, symlink escape checks, sensitive file exclusion,
  command block list, optional allow/deny command lists and audit log.
- `shell=False` command execution with timeouts and output limits.
- Atomic file writes, unified diff patches, multi-file rollback on write
  failure, and a SQLite backup for every overwritten file.
- `local-agent rollback [PATH] [--list] [-y]` to list or restore backups.
- Secret redaction in audit entries and logs.
- SQLite memory for sessions, tasks, audit rows, backups and project summaries.
- CLI commands: `init`, `doctor`, `models`, `status`, `history`, `config`,
  `run`, `task` (alias), `interactive`, `rollback`, `version`.
- Test suite that runs offline with a scripted provider and mocked HTTP.
- Cross-platform CI matrix (Linux, Windows, macOS; Python 3.12 and 3.13).

### Security

- File contents are treated as untrusted data in the system prompt.
- Symlinks are skipped in repository scans and listings.
- Excluded directories such as `.git` and `node_modules` are never written.
- README, security model and limitations are documented.

### Known limitations

- No OS-level sandbox. Approved tools run with the user's permissions.
- Live Ollama model behavior was not verified in this release preparation.
- Linux, macOS and Python 3.13 require successful GitHub Actions runs.
- Interactive mode is covered by unit tests, not by a live-model test.
