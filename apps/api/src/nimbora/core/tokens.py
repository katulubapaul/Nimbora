"""Opaque bearer tokens: 256 random bits with a type prefix, stored only as SHA-256 hashes.

SHA-256 (not a slow password hash) is appropriate because the tokens are high-entropy random
values; brute-forcing a 256-bit secret from its hash is infeasible.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Literal

TokenKind = Literal["session", "api_token"]

PREFIXES: dict[TokenKind, str] = {"session": "nbs_", "api_token": "nbt_"}
_TOKEN_PATTERN = re.compile(r"^(nbs|nbt|nbi)_[A-Za-z0-9_-]{43}$")
INVITATION_PREFIX = "nbi_"
DISPLAY_PREFIX_LENGTH = 12  # e.g. "nbt_AbCd1234": enough to recognize, useless to attack


def generate(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def is_well_formed(token: str) -> bool:
    return bool(_TOKEN_PATTERN.fullmatch(token))


def kind_of(token: str) -> TokenKind | None:
    if not is_well_formed(token):
        return None
    for kind, prefix in PREFIXES.items():
        if token.startswith(prefix):
            return kind
    return None


def display_prefix(token: str) -> str:
    return token[:DISPLAY_PREFIX_LENGTH]
