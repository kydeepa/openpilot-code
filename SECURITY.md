# Security Policy

## Supported versions

Only the latest release on the main branch receives security fixes.

## Reporting a vulnerability

Do not open a public issue for a security problem. Use the repository's
**Security** tab and **Report a vulnerability** (GitHub private vulnerability
reporting), or contact a maintainer directly. Include:

- a description of the problem
- steps to reproduce it
- the affected version
- any suggested fix

We aim to reply within a few days.

## Security model

Read [docs/security.md](docs/security.md) before you report a design issue.
In short:

- The agent works inside one workspace folder. Paths outside it are refused,
  including `..` and symlinks that point outside.
- Sensitive files (`.env*`, keys, credentials) are never read, listed or written.
- Commands run with `shell=False` and an argument list. Many commands are blocked.
- Every write and command needs approval by default.
- File content from the repository is untrusted data. The system prompt tells
  the model not to follow instructions in files.

## Known limitations

- **No OS-level sandbox.** local-agent does not use containers, seccomp,
  namespaces or a restricted user. A tool that is approved runs with your user
  permissions. Review each approval prompt.
- The policy engine is a guard in the application, not a kernel boundary.
- The model can still make wrong edits. Keep projects under version control
  and use `local-agent rollback` or git to undo them.
