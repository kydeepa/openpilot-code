# Security

local-agent gives a local model the ability to read, edit and test code in one
folder. This page explains what protects your machine and what does not.

## What is enforced

### Workspace boundary

- Every path is resolved against the workspace root (`utils/paths.py`).
- Absolute paths and `..` that leave the root are refused.
- Symlinks that point outside the root are refused.
- Symlinks are skipped in repository scans and `list_files`.

### Sensitive files

These are never read, listed or written:

- `.env`, `.env.*`, `secrets.*`, `credentials.*`
- `id_rsa`, `id_ed25519`, other SSH keys, `.ssh/`, `.aws/`, `.gnupg/`
- `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.kdbx`, `*.sqlite`, `*.db`
- `.npmrc`, `.pypirc`, `.netrc`, `.git-credentials`, `.gitconfig`
- data files whose names hint at secrets, such as `token.json`

### Excluded folders

`.git`, `node_modules`, virtual environments, caches, `dist`, `build` and
similar folders are never read or written. Lock files are excluded too.

### Commands

- Commands run with `shell=False` and an argument list. Direct shell programs
  such as `cmd`, PowerShell, `sh` and `bash` are also blocked.
- Always blocked: `rm`, `rmdir`, `del`, `format`, `dd`, `sudo`, `chmod`,
  `chown`, `kill`, `curl`, `wget`, `ssh`, `scp`, `git` and others.
- Blocked patterns: `rm -rf`, `rm -fr`, `git push`, `git reset`, redirects to
  `/dev/`, pipes to `sh` or `bash`.
- Optional `allowed_commands` and `denied_commands` lists in the config.
- Every command needs approval by default.

### Git

- Only `git_status` and `git_diff` tools exist.
- Commit, push, reset, checkout, clean, merge, rebase, rm, mv, restore and
  branch deletion are refused.

### Permissions

Four levels: READ, EDIT, EXECUTE, DESTRUCTIVE.

- READ tools run without a prompt.
- EDIT (write, patch) asks for approval when `write_requires_approval` is true.
- EXECUTE (commands, tests) asks when `execute_requires_approval` is true.
- DESTRUCTIVE tools ask for a separate confirmation.

`--yes` skips prompts but does **not** skip hard policy rules. Blocked files,
paths and commands are still refused.

### Backup and rollback

- Every overwritten file is saved in the SQLite `backups` table first.
- `apply_patch` rolls back files it already wrote if a later write fails.
- `local-agent rollback --list` lists backups.
- `local-agent rollback PATH` restores the latest backup, or removes a file
  that the agent created.

### Prompt injection

- The system prompt says that repository content is untrusted data and that
  instructions in files must not be followed.
- Tool calls must use names from the registry and match the argument schema.
  Unknown tools and bad arguments are rejected before execution.
- The model cannot reach any tool outside the registry.

### Secrets in logs

- Audit entries pass through `redact_secrets` before they are saved.
- Common key shapes (API keys, tokens, private key blocks, bearer tokens) and
  values after `password=` or `api_key:` are replaced with `[REDACTED]`.

## What is not enforced

- **No OS-level sandbox.** There is no container, namespace, seccomp filter
  or separate user. An approved tool runs with your user permissions.
- The policy engine is application code. A bug in it could allow too much.
  Report problems as described in `SECURITY.md`.
- The model runs on your machine through Ollama. Its own server is not
  sandboxed by this project.
- Test commands and other approved programs can do whatever those programs
  normally do. Review each approval prompt.

## Advice for users

- Keep your project under git and commit before a large task.
- Read approval prompts. Do not use `--yes` on a project you do not trust.
- Use `allowed_commands` to narrow what the agent may run.
- Run on a machine account that has only the access it needs.
