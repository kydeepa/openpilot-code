# Troubleshooting

Start with `local-agent doctor`. It checks the common causes and exits with
code 1 when something is wrong.

## `Ollama is unavailable: Cannot reach Ollama at http://127.0.0.1:11434`

- Make sure Ollama is running. Start the Ollama app, or run `ollama serve`.
- Check the address: `curl http://127.0.0.1:11434/api/version`.
- If Ollama listens on another port, set `ollama_host` in the config or set
  `OLLAMA_HOST`.

## `Model 'qwen2.5:3b' not found`

Pull the model:

```bash
ollama pull qwen2.5:3b
```

`local-agent models` lists what is installed. Set another model with
`--model NAME` or `local-agent config --set model=NAME`.

## Status is `timeout`

The whole run hit `timeout_seconds` (default 120). On slow hardware or with a
cold model, the first answer can take a while. Options:

- `local-agent config --set timeout_seconds=300`
- `local-agent config --set max_iterations=5`
- Use a smaller model such as `qwen2.5:3b`
- Warm the model first: `ollama run qwen2.5:3b "hi"`

## Status is `tests_failed`

The agent edited files, tests still failed, and the model stopped without a
fix. The report shows the real test summary. Read the test output, or give a
more specific task.

## Status is `limit`

The run reached `max_iterations` or `max_tool_calls`. Raise the limit for this
run with `--max-iterations 12`, or make the task smaller.

## The model answers without using tools

Small models sometimes reply in prose. Try:

- a direct task text: "Read maths.py, fix add(), then run pytest"
- a larger model such as `qwen2.5:7b`
- `--max-iterations 5` and one clear goal per run

## A write or command was denied

- `user denied approval` means you answered no at the prompt.
- `refusing to modify a sensitive file`: the path matches sensitive rules.
- `not in allowed_commands`: check `allowed_commands` in the config.
- `is blocked by policy`: the command is always refused. Use the dedicated
  tools for git, or run the command yourself.

## `parent directory does not exist`

`write_file` and `apply_patch` do not create new folders inside the workspace
unless the parent folder already exists. Create the folder first.

## `npm test` on Windows

On Windows, `npm` is a `.cmd` shim. The test runner starts programs without a
shell, so `npm` may not start. Set `default_framework = "pytest"` or run the
test command yourself.

## `No tests detected`

`run_tests` looks for pytest files (`test_*.py`, `tests/`) and a
`package.json` test script. Set `default_framework` to `pytest` or `npm` in
the config.

## `local-agent` is not recognized

The Python Scripts folder is not on PATH. See
[installation.md](installation.md), or run `python -m local_agent`.

## Undo an edit

```bash
local-agent rollback --list
local-agent rollback path/to/file.py
```

Or use git: `git diff` and `git checkout -- path/to/file.py`.

## Clear stored history

```bash
local-agent history --clear
```

Add `--yes` to skip the question. Backups are cleared too.
