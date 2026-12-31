## What changed

Describe the change in one or two sentences.

## Why

Link the issue or explain the need.

## How it was tested

- [ ] `python -m ruff check src tests`
- [ ] `python -m ruff format --check src tests`
- [ ] `python -m pytest -q`
- [ ] Manual check with Ollama (if the change touches the agent loop)

## Checklist

- [ ] Policy checks still apply to every new tool or command path.
- [ ] Tests are offline and deterministic.
- [ ] `CHANGELOG.md` is updated for user-facing changes.
- [ ] Docs match the new behavior.
- [ ] No secrets, keys or personal paths are in the diff.
