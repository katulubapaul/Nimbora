from __future__ import annotations

import json
import logging

import pytest
import structlog

from nimbora.core.config import Settings
from nimbora.core.logging import (
    REDACTED,
    configure_logging,
    get_logger,
    redact_processor,
    redact_url_credentials,
)


def test_sensitive_keys_are_redacted_recursively() -> None:
    event = {
        "event": "login",
        "password": "hunter2",
        "Authorization": "Bearer abc",
        "nested": {"api_key": "k", "safe": "visible", "items": [{"client_secret": "s"}]},
        "session_token": "t",
        "user": "alice",
    }
    result = redact_processor(None, "info", event)
    assert result["password"] == REDACTED
    assert result["Authorization"] == REDACTED
    assert result["session_token"] == REDACTED
    assert result["nested"]["api_key"] == REDACTED
    assert result["nested"]["items"][0]["client_secret"] == REDACTED
    assert result["nested"]["safe"] == "visible"
    assert result["user"] == "alice"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgresql+asyncpg://nimbora:pw@db:5432/x",
            f"postgresql+asyncpg://{REDACTED}@db:5432/x",
        ),
        (
            "connect to redis://:pw@cache:6379/0 failed",
            f"connect to redis://{REDACTED}@cache:6379/0 failed",
        ),
        ("https://example.com/path", "https://example.com/path"),
    ],
)
def test_url_credentials_are_redacted(raw: str, expected: str) -> None:
    assert redact_url_credentials(raw) == expected


def test_json_logs_are_redacted_end_to_end(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(Settings(_env_file=None, log_format="json"))
    try:
        get_logger("test").info("event", token="abc123", note="ok")
        out = capsys.readouterr().out.strip().splitlines()[-1]
        record = json.loads(out)
        assert record["token"] == REDACTED
        assert record["note"] == "ok"
        assert record["level"] == "info"
        assert "abc123" not in out
    finally:
        structlog.reset_defaults()
        logging.getLogger().handlers = []
