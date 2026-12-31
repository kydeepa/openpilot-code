# Release checklist

This project is prepared locally for its first public repository. Do not push,
create a public repository, or publish a release without maintainer approval.

## Before publishing the repository

1. Review `git status` and the full staged diff. Confirm that no local progress
   notes, credentials, databases, caches, or virtual environments are staged.
2. Run the checks from the repository root:

   ```bash
   python -m pip install -e ".[dev]" pip-audit
   python -m ruff check src tests
   python -m ruff format --check src tests
   python -m pytest -q
   python -m pip_audit --local
   ```

3. Wait for the GitHub Actions matrix to pass on Ubuntu, Windows, and macOS
   with Python 3.12 and 3.13. This repository does not require Ollama in CI.
4. Review repository settings and enable the available secret scanning and
   private vulnerability reporting features. The local repository cannot
   verify GitHub account or repository settings.
5. Confirm that the configured default branch is `main` and that the
   `contents: read` workflow permission remains in effect.

## First release

- Package version: `0.1.0` in `pyproject.toml` and `local_agent.__version__`.
- Summarize user-visible changes from the `Unreleased` section of
  `CHANGELOG.md` in the GitHub release notes.
- Add a version tag only after the public repository exists and its CI matrix
  has passed. No tag or release is created by this project workflow.
- Do not claim a live Ollama model run or cross-platform verification unless
  those checks actually pass.

## Known verification boundary

Local validation covers Python 3.12 on Windows. Linux, macOS and Python 3.13
depend on the configured GitHub Actions matrix. Live-model behavior depends on
an installed Ollama server and pulled model and is not part of the offline
test suite.
