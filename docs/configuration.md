# Configuration

local-agent reads one TOML file and a few environment variables. Environment
variables win over the file.

- Config file: `~/.config/local-agent/config.toml`
- Override path: `LOCAL_AGENT_CONFIG=/path/to/config.toml`
- Data folder: platform data folder. Override with `LOCAL_AGENT_DATA_DIR`.

Run `local-agent init` to write a starter config. Use `local-agent config` to
show values and `local-agent config --set key=value` to change them.

## Example config

```toml
[ollama]
host = "http://127.0.0.1:11434"
model = "qwen2.5:3b"

[agent]
model = "qwen2.5:3b"
timeout_seconds = 120.0
max_iterations = 8
max_tool_calls = 40
max_context_chars = 120000
max_file_bytes = 200000
max_command_seconds = 180.0
max_command_output_chars = 20000
workspace = "/path/to/your/project"

[permissions]
write_requires_approval = true
execute_requires_approval = true
destructive_requires_confirmation = true
allowed_commands = []
denied_commands = []

[tools]
read_file_max_chars = 20000
search_max_results = 50
search_max_chars = 12000
list_files_max_entries = 300

[ui]
show_progress = true
show_stream = true
color = true

[testing]
pytest_args = []
timeout_seconds = 300.0

[memory]
enabled = true
store_path = ""
keep_sessions = 50
```

## Settings

| Section | Key | Meaning |
| --- | --- | --- |
| `ollama` | `host` | Ollama server URL |
| `ollama` | `model` | Model name |
| `agent` | `model` | Model name (same as `ollama.model`) |
| `agent` | `timeout_seconds` | Whole-run time limit |
| `agent` | `max_iterations` | Model turns per run (1 to 50) |
| `agent` | `max_tool_calls` | Tool calls per run (1 to 500) |
| `agent` | `max_context_chars` | History budget sent to the model |
| `agent` | `max_file_bytes` | Largest file the agent will read or write |
| `agent` | `max_command_seconds` | Command time limit |
| `agent` | `max_command_output_chars` | Command output limit |
| `agent` | `workspace` | Project folder |
| `permissions` | `write_requires_approval` | Ask before edits |
| `permissions` | `execute_requires_approval` | Ask before commands |
| `permissions` | `destructive_requires_confirmation` | Extra confirm for destructive tools |
| `permissions` | `allowed_commands` | If not empty, only these programs may run |
| `permissions` | `denied_commands` | Extra programs to refuse |
| `tools` | `read_file_max_chars` | Read output limit |
| `tools` | `search_max_results` | Search hit limit |
| `tools` | `search_max_chars` | Search output limit |
| `tools` | `list_files_max_entries` | Listing limit |
| `ui` | `show_progress` | Show step messages |
| `ui` | `show_stream` | Stream model tokens |
| `ui` | `color` | Use color in the terminal |
| `testing` | `default_framework` | Force `pytest` or `npm` (empty = detect) |
| `testing` | `pytest_args` | Extra pytest arguments |
| `testing` | `timeout_seconds` | Test time limit |
| `memory` | `enabled` | Use SQLite memory and backups |
| `memory` | `store_path` | Custom SQLite file path |
| `memory` | `keep_sessions` | Sessions kept by `history --clear` |

## Environment variables

| Name | Effect |
| --- | --- |
| `LOCAL_AGENT_CONFIG` | Config file path |
| `LOCAL_AGENT_DATA_DIR` | Data folder |
| `LOCAL_AGENT_MODEL` | Model name |
| `OLLAMA_HOST` | Ollama URL |
| `LOCAL_AGENT_TIMEOUT` | Whole-run seconds |
| `LOCAL_AGENT_MAX_ITERATIONS` | Iteration limit |
| `LOCAL_AGENT_MAX_TOOL_CALLS` | Tool call limit |
| `LOCAL_AGENT_WORKSPACE` | Workspace folder |

## Settings changeable with `config --set`

`model`, `ollama_host`, `workspace`, `timeout_seconds`, `max_iterations`,
`max_tool_calls`, `max_file_bytes`, `max_command_seconds`,
`max_command_output_chars`, `default_framework`.

Shell execution is disabled by policy and cannot be enabled through config.
Older `allow_shell` entries are ignored.

Example:

```bash
local-agent config --set model=qwen2.5:7b --set max_iterations=6
```
