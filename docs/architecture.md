# Architecture

local-agent is a small Python package. The CLI wires together a model
provider, a tool registry, a policy engine and a SQLite store.

## Diagram

```
                    +----------------------------+
                    |   CLI (typer + rich)       |
                    |   cli/main.py, cli/ui.py   |
                    +-------------+--------------+
                                  |
              +-------------------+-------------------+
              |                                       |
     +--------v---------+                   +---------v--------+
     |  AgentLoop       |                   |  Commands        |
     |  agents/loop.py  |                   |  init doctor     |
     +---+----------+---+                   |  models status   |
         |          |                       |  config history  |
         |          |                       |  rollback        |
         v          v                       +------------------+
  +-----------+  +------------------+
  | Ollama    |  | ToolRegistry     |
  | Provider  |  | tools/registry.py|
  | models/   |  +---------+--------+
  | ollama.py |            |
  +-----------+   +--------v--------------------------------------+
                  |  Tools (tools/)                               |
                  |  list_files read_file search_code             |
                  |  write_file apply_patch                       |
                  |  run_command run_tests git_status git_diff    |
                  +--------+--------------------------------------+
                           |
                  +--------v-----------+
                  | PolicyEngine       |
                  | security/policy.py |
                  +--------+-----------+
                           |
            +--------------+--------------+
            |                             |
    +-------v--------+          +---------v--------+
    | utils/paths.py |          | store/db.py      |
    | boundary check |          | SQLite: sessions |
    |                |          | tasks audit      |
    |                |          | backups          |
    +----------------+          +---------+--------+
                                        |
                               +--------v--------+
                               | store/backups.py|
                               | restore_backup  |
                               +-----------------+
```

## Request flow

1. `cli/main.py` loads config (`config/settings.py`), resolves the workspace,
   opens the SQLite store and builds a `ToolContext` with a `PolicyEngine`.
2. `AgentLoop` scans the repository (`repo/scanner.py`) and adds a short tree
   to the history.
3. Each iteration sends the system prompt, trimmed history and tool schemas to
   `OllamaProvider`.
4. The provider returns text and/or tool calls. Tool calls are validated by
   `agents/actions.py` and run through `ToolRegistry`.
5. Every tool calls `PolicyEngine` before it touches a file or a command.
   Decisions go to the in-memory audit list and the SQLite audit table.
6. After an edit in a turn, the loop runs the detected test command. Passing
   tests finish the run. Failing tests at the final answer set status
   `tests_failed`.
7. The CLI prints a run report built from the loop result and saves the task
   to SQLite.

## Key modules

| Path | Role |
| --- | --- |
| `cli/main.py` | Commands, wiring, exit codes, report |
| `cli/ui.py` | Terminal output, confirmations, safe markup |
| `agents/loop.py` | Multi-step loop, history trim, limits, test run |
| `agents/actions.py` | JSON fallback parser and tool-call validation |
| `models/ollama.py` | Ollama HTTP client, streaming, tool calls |
| `security/policy.py` | Permissions, boundary, sensitive files, commands |
| `tools/files.py` | List, read, search, write, patch |
| `tools/shell.py` | Command execution (`shell=False`) |
| `tools/tests_tool.py` | Test framework detection and run |
| `tools/git_tool.py` | Read-only git status and diff |
| `store/db.py` | SQLite schema and queries |
| `store/backups.py` | Restore a file from its latest backup |
| `repo/scanner.py` | File scan, tree, language stats |
| `config/settings.py` | TOML and environment config |
| `utils/paths.py` | Workspace path resolution |
| `utils/text.py` | Truncation, secret redaction |

## Design choices

- **One policy gate.** Tools do not decide permissions themselves.
- **Local only.** The only network target is the Ollama host in the config.
- **Observable runs.** The report lists only files changed and tests run by
  the loop itself.
- **Bounded work.** Iterations, tool calls, timeouts and output sizes have
  limits.
