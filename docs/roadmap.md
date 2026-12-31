# Roadmap

This is a direction, not a promise. Items are not done until they have tests.

## 0.1.x - Reliability

- More tests for the agent loop with real tool-call histories.
- Better small-model guidance and prompt tuning.
- Clearer diff output in the terminal.

## 0.2 - Safer execution

- Optional per-command allowlist presets.
- Dry-run mode that shows planned edits without writing.
- Better secret detection for common token formats.

## Later

- Optional OS-level sandbox for command execution, where the platform allows
  it, as an opt-in feature. Until then the docs state clearly that no sandbox
  exists.
- Support for more local model servers through the same provider interface.
- Multi-file patch preview before approval.

## Not planned

- Cloud model APIs and paid services.
- Telemetry or analytics.
- Automatic git commit, push or release actions.
