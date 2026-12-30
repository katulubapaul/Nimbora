"""Envelope encryption and the variable name rules shared with the deploy agent."""

from __future__ import annotations

import base64

import pytest

from nimbora.core import crypto
from nimbora.core.config import Settings
from nimbora.core.env_names import env_problem, name_problem

AD = b"nimbora-variable:org:env:API_KEY"


def test_seal_and_open_round_trip_with_fresh_nonces() -> None:
    key = crypto.generate_key()
    a, b = crypto.seal(key, b"s3cret", AD), crypto.seal(key, b"s3cret", AD)
    assert a != b  # random nonce per seal
    assert b"s3cret" not in a
    assert crypto.open_(key, a, AD) == b"s3cret"


def test_tampering_wrong_key_and_wrong_row_all_fail() -> None:
    key = crypto.generate_key()
    sealed = crypto.seal(key, b"s3cret", AD)
    flipped = sealed[:-1] + bytes([sealed[-1] ^ 1])
    for bad_key, blob, ad in (
        (key, flipped, AD),
        (crypto.generate_key(), sealed, AD),
        (key, sealed, b"nimbora-variable:org:env:OTHER"),  # copied to another row
    ):
        with pytest.raises(crypto.CryptoError, match="does not match"):
            crypto.open_(bad_key, blob, ad)
    with pytest.raises(crypto.CryptoError, match="format"):
        crypto.open_(key, b"\x02" + sealed[1:], AD)
    with pytest.raises(crypto.CryptoError, match="format"):
        crypto.open_(key, b"\x01short", AD)


def test_data_keys_are_bound_to_their_org() -> None:
    kek = crypto.Kek(crypto.generate_key())
    wrapped = kek.wrap(b"k" * 32, "org-a")
    assert kek.unwrap(wrapped, "org-a") == b"k" * 32
    with pytest.raises(crypto.CryptoError):
        kek.unwrap(wrapped, "org-b")
    assert len(kek.id) == 16
    assert kek.id != crypto.Kek(crypto.generate_key()).id


def test_parse_key_accepts_standard_and_url_safe_base64() -> None:
    raw = bytes(range(32))
    assert crypto.parse_key(base64.b64encode(raw).decode()) == raw
    assert crypto.parse_key(base64.urlsafe_b64encode(raw).decode().rstrip("=")) == raw
    with pytest.raises(crypto.CryptoError, match="32 bytes"):
        crypto.parse_key(base64.b64encode(b"short").decode())
    with pytest.raises(crypto.CryptoError, match="base64"):
        crypto.parse_key("not base64!!")


def test_settings_reject_an_unusable_secrets_key() -> None:
    with pytest.raises(ValueError, match="NIMBORA_SECRETS_KEY is not usable"):
        Settings(_env_file=None, secrets_key="abc")  # type: ignore[call-arg]
    ok = Settings(_env_file=None, secrets_key=base64.b64encode(b"x" * 32).decode())  # type: ignore[call-arg]
    assert "x" * 8 not in repr(ok)
    assert Settings(_env_file=None, secrets_key="").secrets_key is None  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("name", "fragment"),
    [
        ("lower", "UPPER_SNAKE_CASE"),
        ("1START", "UPPER_SNAKE_CASE"),
        ("A-B", "UPPER_SNAKE_CASE"),
        ("A" * 129, "UPPER_SNAKE_CASE"),
        ("PORT", "cannot be overridden"),
        ("NIMBORA_TOKEN", "cannot be overridden"),
        ("AWS_ACCESS_KEY_ID", "cannot be overridden"),
        ("ECS_CONTAINER_METADATA_URI", "cannot be overridden"),
    ],
)
def test_name_rules(name: str, fragment: str) -> None:
    assert fragment in (name_problem(name) or "")


def test_env_limits_never_mention_values() -> None:
    assert name_problem("DATABASE_URL") is None
    assert name_problem("_PRIVATE") is None
    assert env_problem({"A": "1", "PGHOST": "db"}) is None  # PG* only clash with a Nimbora DB
    big = "v" * (32 * 1024 + 1)
    assert env_problem({"A": big}) == "The value of A is larger than 32 KiB."
    assert env_problem({"A": "x\x00y"}) == "The value of A contains a NUL character."
    assert "64 KiB" in (env_problem({"A": "v" * 32768, "B": "v" * 32768, "C": "v"}) or "")
    assert "200" in (env_problem({f"V{i}": "" for i in range(201)}) or "")
