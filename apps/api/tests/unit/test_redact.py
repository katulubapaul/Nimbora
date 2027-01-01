"""What is removed before text goes to a model provider."""

from __future__ import annotations

import pytest

from nimbora.modules.assistant.redact import MARK, redact


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nabc\n-----END RSA PRIVATE KEY-----", "MIIEow"),
        ("Authorization: Bearer abcdefghijklmnopqrstuvwx", "abcdefghijklmnopqrstuvwx"),
        (
            "git clone https://ghp_abcdefghijklmnopqrstuvwxyz0123456789@github.com/x",
            "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        ),
        ("DATABASE_URL=postgres://app:hunter2pass@db:5432/app", "hunter2pass"),
        ("password=swordfish", "swordfish"),
        ('"api_key": "sk_live_abcdefghijklmnop1234"', "sk_live_abcdefghijklmnop1234"),
        ("DB_PASSWORD: 'p@ss w0rd'", "p@ss w0rd"),
        (
            "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
            "eyJhbGciOiJIUzI1NiJ9",
        ),
        ("key " + "a1b2" * 12, "a1b2" * 12),
        ("xoxb-1234567890-abcdefghij", "xoxb-1234567890-abcdefghij"),
    ],
)
def test_common_secret_shapes(text: str, secret: str) -> None:
    out, n = redact(text)
    assert secret not in out, out
    assert MARK in out
    assert n >= 1


def test_known_values_are_removed_exactly_and_longest_first() -> None:
    out, n = redact("got abc-SECRET-123 and abc-SECRET", ["abc-SECRET", "abc-SECRET-123", "x"])
    assert out == f"got {MARK} and {MARK}"
    assert n == 2


def test_ordinary_build_output_survives() -> None:
    log = (
        "#12 [4/6] RUN npm ci\n"
        "npm ERR! Cannot find module 'express'\n"
        "commit 3f2a1b4c5d6e7f8091a2b3c4d5e6f708192a3b4c\n"
        "image sha256:" + "ab" * 32 + "\n"
        'ERROR: failed to solve: process "/bin/sh -c npm run build" did not complete'
    )
    out, n = redact(log)
    assert out == log
    assert n == 0
