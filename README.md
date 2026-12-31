# local-agent

Free, open-source, local-first AI coding agent.

`local-agent` works on one project folder with a local
[Ollama](https://ollama.com) model. It has no paid APIs, no cloud service and
no telemetry. After install it runs offline against your own Ollama server.

## Features

- **Local models**: talks to Ollama over HTTP. It uses provider tool calls when
  the model supports them, and falls back to a strict JSON action parser.
- **Nine tools**: `list_files`, `read_file`, `search_code`, `write_file`,
  `apply_patch`, `run_command`, `run_tests`, `git_status`, `git_diff`.
- **Safe edits**: atomic writes, unified-diff patches that roll back partial
  writes, and a real backup record for every overwritten file. Restore with
  `local-agent rollback`.
- **Permission policy**: every tool goes through one policy engine. It blocks
  path traversal, symlink escapes, sensitive files (`.env*`, keys), generated
  folders and dangerous commands. Approvals are grouped by level: READ, EDIT,
  EXECUTE, DESTRUCTIVE. You can set `allowed_commands` and `denied_commands`.
- **Prompt-injection resistance**: file contents are treated as untrusted data.
  The model cannot call tools outside the registry. Unknown tool names and bad
  arguments are rejected before any execution.
- **Real reports**: the run report lists iterations, tool calls, changed files
  and the real test summary. It never claims a change or a test result that did
  not happen.
- **SQLite memory**: sessions, tasks, audit rows, backups and project summaries
  are stored locally. Audit entries are redacted for secrets.
- **Read-only git**: `git_status` and `git_diff` only. Git commands that change
  state are blocked.

## Requirements

- Python 3.12 or newer
- [Ollama](https://ollama.com/download) running locally (default
  `http://127.0.0.1:11434`)
- A pulled model, for example:

```bash
ollama pull qwen2.5:3b
# or, for better quality on larger machines:
ollama pull qwen2.5:7b
```

## Install

Windows PowerShell:

```powershell
cd local-agent
py -3.12 -m pip install -e ".[dev]"
```

Windows CMD:

```bat
cd local-agent
py -3.12 -m pip install -e ".[dev]"
```

Linux and macOS:

```bash
cd local-agent
python3.12 -m pip install -e ".[dev]"
```

This installs the `local-agent` command. If your terminal cannot find it, run
`python -m local_agent` instead, or add the Python Scripts folder to PATH.
See [docs/installation.md](docs/installation.md) for details.

## Quick start

```bash
cd your-project
local-agent init                 # write the config for this folder
local-agent doctor               # check Python, Ollama, model, git, tests
local-agent "write a slugify function in utils.py and test it"
```

Bare `local-agent "task"` is a shortcut for `local-agent run "task"`.

## Commands

| Command | What it does |
| --- | --- |
| `local-agent init` | Create `~/.config/local-agent/config.toml`. Options: `--model`, `--workspace`, `--force`. |
| `local-agent doctor` | Check Python, config, Ollama, model, data folder, git and test detection. Exits 1 on a failure. |
| `local-agent models` | List installed Ollama models and mark the current one. |
| `local-agent status` | Show config, workspace and store counts. |
| `local-agent history` | Show sessions, tasks and recent audit decisions. `--clear` deletes history and backups (`--keep N` keeps newest sessions, `--yes` skips the prompt). |
| `local-agent config` | Show settings. `--set key=value` saves a change (repeatable). `--show` prints JSON. |
| `local-agent run "task"` | Run one task. Options: `-m/--model`, `-y/--yes`, `--stream/--no-stream`, `--max-iterations`, `-w/--workspace`. |
| `local-agent interactive` | REPL with `/help`, `/status`, `/history`, `/clear`, `/model <name>`, `/quit`. |
| `local-agent rollback [PATH]` | List backups (`--list`) or restore the latest backup for `PATH`. `--yes` skips the prompt. |
| `local-agent version` | Print the version (`--version` also works). |

`config --set` accepts: `model`, `ollama_host`, `workspace`, `timeout_seconds`,
`max_iterations`, `max_tool_calls`, `max_file_bytes`, `max_command_seconds`,
`max_command_output_chars`, `default_framework`.

Exit codes for `run`: 0 for `completed`, `cancelled` or `limit`; 1 for `error`,
`timeout` or `tests_failed`.

## Approvals and safety

By default, file edits and commands ask for a yes/no confirmation in the
terminal. Use `--yes` to skip approval prompts. This does **not** bypass hard
policy rules: blocked commands, sensitive files, path escapes and destructive
actions are still refused.

The policy engine blocks:

- paths that escape the workspace (absolute paths, `..`, symlinks outside)
- sensitive files such as `.env*`, `id_rsa`, `*.pem`, `credentials.json`
- excluded folders: `.git`, `node_modules`, `dist`, `build`, caches and similar
- commands: `rm`, `sudo`, `chmod`, `kill`, `curl`, `wget`, `ssh`, `git`, and
  shell interpreters (`cmd`, PowerShell, `sh`, `bash`, and others), shell
  patterns such as `rm -rf`, `git push`, `git reset`, redirects to `/dev/`
- shell mode in `run_command`: commands run as an argument list without a shell

All decisions are written to an audit log (in memory and in SQLite), with
secret values redacted.

**No OS-level sandbox.** local-agent does not use containers, namespaces or a
restricted user. An approved tool runs with your user permissions. Read
[docs/security.md](docs/security.md) for the full model.

## Limitations

- No OS-level sandbox.
- Live Ollama model behavior was not verified in this release preparation.
  Model tool-calling reliability varies; the offline suite uses mocked HTTP.
- Windows, Linux, macOS and Python 3.13 require successful GitHub Actions runs;
  they were not all available for local verification.
- `run_tests` starts programs without a shell, so the `npm` `.cmd` shim on
  Windows may not start. Use pytest or run npm tests yourself.
- Interactive mode is covered by unit tests, not by a live-model test.
- `local-agent` does not commit, push or create releases.

## Configuration

Config file: `~/.config/local-agent/config.toml` (override with
`LOCAL_AGENT_CONFIG`). Data folder: platform data dir (override with
`LOCAL_AGENT_DATA_DIR`).

Environment overrides: `LOCAL_AGENT_MODEL`, `OLLAMA_HOST`, `LOCAL_AGENT_TIMEOUT`,
`LOCAL_AGENT_MAX_ITERATIONS`, `LOCAL_AGENT_MAX_TOOL_CALLS`,
`LOCAL_AGENT_WORKSPACE`.

See [docs/configuration.md](docs/configuration.md) for every setting.

## Docs

- [Architecture](docs/architecture.md)
- [Installation](docs/installation.md)
- [Configuration](docs/configuration.md)
- [Security](docs/security.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Roadmap](docs/roadmap.md)
- [Changelog](CHANGELOG.md)
- [Contributing](CONTRIBUTING.md)
- [Release checklist](docs/releasing.md)

## Testing

```bash
python -m ruff check src tests
python -m ruff format --check src tests
python -m pytest -q
```

The test suite does not need Ollama. It uses a fake provider and
`httpx.MockTransport`. CI runs it on Linux, Windows and macOS with Python 3.12
and 3.13.

## License

Apache-2.0. See [LICENSE](LICENSE).
