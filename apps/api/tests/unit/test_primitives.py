from __future__ import annotations

import itertools
import time
import uuid

import pytest

from nimbora.core import tokens
from nimbora.core.ids import uuid7
from nimbora.modules.orgs.permissions import (
    ROLE_PERMISSIONS,
    TOKEN_SCOPABLE,
    Permission,
    Role,
    effective_permissions,
)


def test_uuid7_version_variant_and_time_order() -> None:
    first = uuid7()
    time.sleep(0.002)
    second = uuid7()
    assert first.version == 7
    assert first.variant == uuid.RFC_4122
    assert first < second
    ts_ms = first.int >> 80
    assert abs(ts_ms - time.time() * 1000) < 5_000
    assert len({uuid7() for _ in range(10_000)}) == 10_000


def test_tokens_are_prefixed_random_and_hashed() -> None:
    a = tokens.generate("nbs_")
    b = tokens.generate("nbs_")
    assert a != b
    assert tokens.is_well_formed(a)
    assert tokens.kind_of(a) == "session"
    assert tokens.kind_of(tokens.generate("nbt_")) == "api_token"
    assert tokens.kind_of(tokens.generate("nbi_")) is None  # invitations are not bearer tokens
    assert len(tokens.hash_token(a)) == 32
    assert tokens.display_prefix(a) == a[:12]


@pytest.mark.parametrize(
    "bad", ["", "nbs_", "nbs_short", "xyz_" + "a" * 43, "nbs_" + "a" * 44, "nbs_" + "!" * 43]
)
def test_malformed_tokens(bad: str) -> None:
    assert tokens.kind_of(bad) is None


def test_roles_are_strictly_nested() -> None:
    order = [Role.VIEWER, Role.DEVELOPER, Role.ADMIN, Role.OWNER]
    for lower, higher in itertools.pairwise(order):
        assert ROLE_PERMISSIONS[lower] < ROLE_PERMISSIONS[higher]
    assert ROLE_PERMISSIONS[Role.OWNER] == frozenset(Permission)


def test_token_scopes_never_include_token_or_owner_management() -> None:
    perms = effective_permissions(Role.OWNER, frozenset(p.value for p in Permission))
    assert perms == TOKEN_SCOPABLE
    assert Permission.TOKEN_WRITE not in perms
    assert Permission.OWNER_MANAGE not in perms


def test_token_scopes_are_capped_by_role() -> None:
    perms = effective_permissions(Role.VIEWER, frozenset({"project:write", "project:read"}))
    assert perms == {Permission.PROJECT_READ}
