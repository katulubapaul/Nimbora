"""The published OpenAPI document (docs/api/openapi.json) matches the code."""

from __future__ import annotations

from scripts.export_openapi import OUT, document, render


def test_published_openapi_is_current() -> None:
    assert OUT.exists(), "Run: uv run python scripts/export_openapi.py"
    assert OUT.read_text() == render(), (
        "docs/api/openapi.json is stale. Run: uv run python scripts/export_openapi.py"
    )


def test_document_covers_the_api() -> None:
    spec = document()
    paths = spec["paths"]
    assert len(paths) > 80
    assert (
        "/api/v1/orgs/{org_slug}/projects/{project_slug}/environments/{env_name}/deployments"
        in paths
    )
