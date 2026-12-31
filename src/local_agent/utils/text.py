"""Text output helpers with hard size limits and secret redaction."""

from __future__ import annotations

import re

#: Patterns that look like credentials. They are replaced before text is
#: written to a log, an audit row or a report.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{16,})\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,})\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\b(github_pat_[A-Za-z0-9_]{20,})\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\b(AKIA[0-9A-Z]{16})\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(xox[abprs]-[A-Za-z0-9-]{10,})\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/-]{12,}=*"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)"
            r"(\s*[:=]\s*)(['\"]?)([^\s'\"]{4,})\3"
        ),
        r"\1\2\3[REDACTED]\3",
    ),
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
)


def truncate(text: str, limit: int) -> tuple[str, bool]:
    """Cut ``text`` to at most ``limit`` characters.

    Returns the trimmed text and whether anything was cut. The cut is marked
    so the model and the user know the output was reduced.
    """
    if limit <= 0:
        return "", text != ""
    if len(text) <= limit:
        return text, False
    marker = f"\n... [output truncated: showing first {limit - 80} of {len(text)} chars] ...\n"
    keep = max(0, limit - len(marker))
    return text[:keep] + marker, True


def truncate_middle(text: str, limit: int) -> str:
    """Keep the start and end of ``text``, which suits diffs and logs."""
    if len(text) <= limit:
        return text
    marker = "\n... [truncated] ...\n"
    keep = max(0, limit - len(marker))
    head = keep // 2
    return text[:head] + marker + text[-keep + head :]


def redact_secrets(text: str) -> str:
    """Replace credential-like strings with a placeholder.

    This is a best-effort filter for logs, audit rows and reports. It does not
    make untrusted text safe to execute.
    """
    if not text:
        return text
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def contains_secret(text: str) -> bool:
    """True when ``text`` contains something that looks like a credential."""
    return redact_secrets(text) != text
