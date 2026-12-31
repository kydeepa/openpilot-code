# Contributing to local-agent

Thanks for your interest. This project is small and local-first. Please keep
changes focused and simple.

## Development setup

Requirements: Python 3.12 or newer, git, and optionally Ollama for manual tests.

```bash
git clone <your-fork-url> local-agent
cd local-agent
python -m pip install -e ".[dev]"
```

## Checks

Run all checks before you open a pull request:

```bash
python -m ruff check src tests
python -m ruff format --check src tests
python -m pytest -q
```

The test suite is offline. It uses a scripted provider and `httpx.MockTransport`,
so it does not need Ollama. If you add a network path, mock it.

## Code style

- Ruff handles lint and formatting (line length 100).
- Keep functions small and typed. Use `from __future__ import annotations`.
- Do not add paid services, cloud APIs or telemetry.
- Do not claim a feature works unless a test covers it.

## Security rules

- All file and command tools must go through `PolicyEngine`.
- Never weaken workspace boundary checks or sensitive file rules.
- Commands run with `shell=False` and an argument list.
- Add a test in `tests/test_hardening.py` for every security change.

## Pull requests

- One topic per pull request.
- Describe what changed, how you tested it, and any limitation.
- Update `CHANGELOG.md` under `Unreleased` for user-facing changes.

By contributing you agree that your work is licensed under Apache-2.0.
