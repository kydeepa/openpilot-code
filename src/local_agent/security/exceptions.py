"""Exceptions used by the policy engine and tools."""

from __future__ import annotations


class PolicyDenied(Exception):
    """A request was blocked by a policy rule."""


class WorkspaceError(PolicyDenied):
    """A path resolves outside the workspace."""


class SensitiveFileError(PolicyDenied):
    """The path is a sensitive file that must not be read or changed."""


class PermissionDenied(PolicyDenied):
    """The action needs a permission level that is not available."""
