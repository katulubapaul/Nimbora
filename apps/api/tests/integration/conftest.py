"""Integration tests run against real Postgres and Redis.

Set ``NIMBORA_TEST_DATABASE_URL`` and ``NIMBORA_TEST_REDIS_URL``. CI always sets both; locally the
tests are skipped with an explicit reason when they are missing. A dedicated variable is used so
tests can never run against a database configured for real use via ``NIMBORA_DATABASE_URL``.
"""

from __future__ import annotations

import os

import pytest

DATABASE_URL = os.environ.get("NIMBORA_TEST_DATABASE_URL")
REDIS_URL = os.environ.get("NIMBORA_TEST_REDIS_URL")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if DATABASE_URL and REDIS_URL:
        return
    skip = pytest.mark.skip(
        reason="set NIMBORA_TEST_DATABASE_URL and NIMBORA_TEST_REDIS_URL to run integration tests"
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def database_url() -> str:
    assert DATABASE_URL
    return DATABASE_URL


@pytest.fixture
def redis_url() -> str:
    assert REDIS_URL
    return REDIS_URL
