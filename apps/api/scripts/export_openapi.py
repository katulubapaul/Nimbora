"""Write the published OpenAPI document (docs/api/openapi.json). CI fails when it is stale:
run `uv run python scripts/export_openapi.py` after changing the API."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from nimbora.core.config import Settings
from nimbora.main import create_app

OUT = Path(__file__).resolve().parents[3] / "docs" / "api" / "openapi.json"


def document() -> dict[str, Any]:
    app = create_app(Settings(_env_file=None, expose_openapi=True))  # type: ignore[call-arg]
    spec: dict[str, Any] = app.openapi()
    spec.pop("servers", None)
    return spec


def render() -> str:
    return json.dumps(document(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render())
    sys.stdout.write(f"Wrote {OUT}\n")
