"""Rules for environment variable names and sizes, shared by the API, the worker, and the deploy
agent (which may only import ``core``)."""

from __future__ import annotations

import re

NAME = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
RESERVED = frozenset({"PORT"})
RESERVED_PREFIXES = ("NIMBORA_", "AWS_", "ECS_")
DATABASE_NAMES = frozenset({"PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSSLMODE"})
MAX_VALUE_BYTES = 32 * 1024
MAX_TOTAL_BYTES = 64 * 1024
MAX_VARIABLES = 200


def name_problem(name: str) -> str | None:
    """Why ``name`` cannot be used, or None. Database names are checked separately."""
    if not NAME.fullmatch(name):
        return "Use UPPER_SNAKE_CASE: letters, digits, and underscores."
    if name in RESERVED or name.startswith(RESERVED_PREFIXES):
        return f"{name} is set by Nimbora or the platform and cannot be overridden."
    return None


def env_problem(env: dict[str, str]) -> str | None:
    """Why a complete set of variables cannot be delivered, or None. Never mentions values."""
    if len(env) > MAX_VARIABLES:
        return f"At most {MAX_VARIABLES} variables are allowed."
    total = 0
    for name, value in env.items():
        problem = name_problem(name)
        if problem:
            return problem
        size = len(value.encode())
        if size > MAX_VALUE_BYTES:
            return f"The value of {name} is larger than 32 KiB."
        if "\x00" in value:
            return f"The value of {name} contains a NUL character."
        total += size
    if total > MAX_TOTAL_BYTES:
        return "The variables total more than 64 KiB."
    return None
