"""Operator commands, run on the instance (for example `docker compose exec api python -m
nimbora.admin reset-password alice@example.com`). They use the API's database settings and
are audited as the system.

Passwords are read from a hidden prompt (asked twice) or from stdin, never from arguments,
which end up in shell history and process listings.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence
from typing import IO

from nimbora.core.config import Settings
from nimbora.core.errors import NimboraError
from nimbora.core.runtime import Runtime
from nimbora.modules.identity import service as identity


def _read_password(stdin: IO[str]) -> str:
    if not stdin.isatty():
        return stdin.readline().rstrip("\n")
    first = getpass.getpass("New password (hidden): ")
    if first != getpass.getpass("Repeat it: "):
        raise SystemExit("nimbora.admin: the passwords do not match.")
    return first


async def reset_password(
    settings: Settings, email: str, password: str, *, revoke_tokens: bool
) -> tuple[int, int]:
    runtime = Runtime.create(settings)
    try:
        async with runtime.db.sessionmaker() as db:
            counts = await identity.operator_reset_password(
                db, email=email, new_password=password, revoke_tokens=revoke_tokens
            )
            await db.commit()
            return counts
    finally:
        await runtime.close()


async def run(argv: Sequence[str] | None = None, stdin: IO[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m nimbora.admin", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("reset-password", help="set a user's password and sign them out")
    r.add_argument("email")
    r.add_argument(
        "--revoke-tokens", action="store_true", help="also revoke their API tokens (compromise)"
    )
    args = p.parse_args(argv)
    password = _read_password(stdin or sys.stdin)
    try:
        sessions, tokens = await reset_password(
            Settings(), args.email, password, revoke_tokens=args.revoke_tokens
        )
    except NimboraError as exc:
        print(f"nimbora.admin: {exc}", file=sys.stderr)
        return 1
    print(
        f"Password set for {args.email}. Signed out of {sessions} session(s)"
        + (f"; revoked {tokens} API token(s)." if args.revoke_tokens else ".")
    )
    return 0


def main() -> None:
    sys.exit(asyncio.run(run()))


if __name__ == "__main__":
    main()
