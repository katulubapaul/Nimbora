"""Validators for user- or repository-supplied relative paths and git refs."""

from __future__ import annotations

import re

_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")
_REF_CHARS = re.compile(r"^[A-Za-z0-9._/-]{1,255}$")


def relative_path(value: str) -> str:
    """Accept '' or 'a/b/c' made of safe segments, never '.' or '..' segments."""
    value = value.strip().strip("/")
    if value in ("", "."):
        return value
    if len(value) > 255:
        raise ValueError("Path is too long.")
    for segment in value.split("/"):
        if segment in (".", "..") or not _SEGMENT.fullmatch(segment):
            raise ValueError("Use a relative path made of letters, numbers, '.', '_' and '-'.")
    return value


def git_branch(value: str) -> str:
    """A conservative subset of valid git branch names."""
    value = value.strip()
    if (
        not _REF_CHARS.fullmatch(value)
        or ".." in value
        or value.startswith(("/", "-", "."))
        or value.endswith(("/", ".", ".lock"))
        or "//" in value
    ):
        raise ValueError("Invalid branch name.")
    return value
