"""Builds end to end: real Postgres, Redis, Temporal + worker, simulated GitHub, stand-in buildctl.

The stand-in records exactly what would be sent to BuildKit (arguments, Dockerfile, context,
credentials file). Real BuildKit builds of the same apps run in CI (`builds-e2e` job).
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment

from nimbora.core.config import Settings
from nimbora.core.runtime import Runtime
from nimbora.main import create_app
from nimbora.worker import build_worker
from tests.conftest import SettingsFactory, client_for
from tests.helpers import fake_github as gh
from tests.helpers.archives import targz
from tests.integration.conftest import Api, Databases
from tests.integration.test_sources_detection import connect_github, sign

pytestmark = pytest.mark.integration

FAKE_BUILDCTL = str(Path(__file__).resolve().parents[1] / "helpers" / "fake_buildctl.py")
FASTAPI = {
    "pyproject.toml": '[project]\nname="svc"\ndependencies=["fastapi"]\n',
    "main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
    ".env": "SECRET=do-not-ship\n",
    "bin/entrypoint.sh": "#!/bin/sh\nexec python main.py\n",
}


@dataclass
class B:
    api: Api
    temporal: Client
    settings: Settings
    owner: str
    workdir: Path
    fake: gh.FakeGitHub

    def records(self) -> list[dict[str, Any]]:
        return [json.loads(p.read_text()) for p in sorted(self.workdir.glob("buildctl-*.json"))]


@pytest.fixture
async def b(
    make_settings: SettingsFactory,
    databases: Databases,
    redis_url: str,
    clean_state: None,
    temporal_env: WorkflowEnvironment,
    tmp_path: Path,
) -> AsyncIterator[B]:
    private, public = gh.make_keypair()
    fake = gh.FakeGitHub(public_key=public, repo_files={"index.html": "<h1>hi</h1>"})
    async with gh.FakeGitHubServer(fake) as server:
        settings = make_settings(
            database_url=databases.app_url,
            redis_url=redis_url,
            temporal_address=temporal_env.client.service_client.config.target_host,
            temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}",
            artifacts_dir=tmp_path / "artifacts",
            build_work_dir=tmp_path,
            buildkit_addr=f"unix://{tmp_path}/buildkitd.sock",
            buildctl_path=FAKE_BUILDCTL,
            registry="registry:5000",
            registry_insecure=True,
            registry_username="nimbora",
            registry_password="registry-secret-value",
            builds_per_org_limit=1,
            github_app_id=gh.APP_ID,
            github_app_slug="nimbora-test",
            github_client_id=gh.CLIENT_ID,
            github_client_secret=gh.CLIENT_SECRET,
            github_private_key=private,
            github_webhook_secret=gh.WEBHOOK_SECRET,
            github_api_url=server.url,
            github_web_url=server.url,
        )
        runtime = Runtime.create(settings)
        try:
            async with (
                build_worker(temporal_env.client, runtime),
                client_for(create_app(settings)) as client,
            ):
                api = Api(client)
                owner = await api.signup("owner@example.com")
                await api.create_org(owner, "acme")
                await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
                yield B(api, temporal_env.client, settings, owner, tmp_path, server)
        finally:
            await runtime.close()


async def ready_project(
    b: B, files: dict[str, str | bytes], modes: dict[str, int] | None = None
) -> dict[str, Any]:
    up = await b.api.post(
        "/orgs/acme/projects/web/source/upload",
        b.owner,
        files={"file": ("a.tgz", targz(files, modes=modes))},
    )
    assert up.status_code == 201, up.text
    det = (await b.api.post("/orgs/acme/projects/web/detections", b.owner)).json()
    await asyncio.wait_for(b.temporal.get_workflow_handle(f"detect-{det['id']}").result(), 60)
    det = (await b.api.get(f"/orgs/acme/projects/web/detections/{det['id']}", b.owner)).json()
    assert det["status"] == "succeeded", det
    fields = {
        k: v
        for k, v in det["result"].items()
        if k not in ("root_directory", "confidence", "evidence", "warnings")
    }
    r = await b.api.request(
        "PUT",
        f"/orgs/acme/projects/web/detections/{det['id']}/confirmed-spec",
        b.owner,
        json=fields,
    )
    assert r.status_code == 200, r.text
    return fields


async def finish(b: B, build_id: str) -> dict[str, Any]:
    await asyncio.wait_for(b.temporal.get_workflow_handle(f"build-{build_id}").result(), 60)
    data: dict[str, Any] = (
        await b.api.get(f"/orgs/acme/projects/web/builds/{build_id}", b.owner)
    ).json()
    return data


async def wait_status(b: B, build_id: str, wanted: str) -> None:
    for _ in range(100):
        r = await b.api.get(f"/orgs/acme/projects/web/builds/{build_id}", b.owner)
        if r.json()["status"] == wanted:
            return
        await asyncio.sleep(0.1)
    raise AssertionError(f"build never reached {wanted}")


async def test_build_from_upload(b: B, owner_db: asyncpg.Connection) -> None:
    assert (
        await b.api.post("/orgs/acme/projects/web/builds", b.owner)
    ).status_code == 409  # no spec yet
    await ready_project(b, FASTAPI, modes={"bin/entrypoint.sh": 0o755})
    started = await b.api.post("/orgs/acme/projects/web/builds", b.owner)
    assert started.status_code == 202, started.text
    build = started.json()
    assert build["status"] == "queued"
    assert build["trigger"] == "manual"
    org_id = (await b.api.get("/orgs/acme", b.owner)).json()["id"]
    assert re.fullmatch(
        rf"registry:5000/nimbora/{org_id}/[0-9a-f-]{{36}}:{build['id']}", build["image_ref"]
    )

    done = await finish(b, build["id"])
    assert done["status"] == "succeeded", done
    # The build workflow hands the image to the scanner (Phase 5e); scanning is off here.
    scan = await b.temporal.get_workflow_handle(f"scan-{build['id']}").result()
    assert scan == "skipped"
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", done["image_digest"])
    assert done["started_at"]
    assert done["finished_at"]
    assert done["log_bytes"] > 0

    (rec,) = b.records()
    assert "USER app" in rec["dockerfile"]
    assert rec["dockerfile"].startswith("FROM python:3.13-slim")
    assert ".env" in rec["dockerignore"].splitlines()
    assert "bin/entrypoint.sh" in rec["executables"]
    assert rec["config_mode"] == "0o600"
    assert rec["output"]["name"] == done["image_ref"]
    assert not any("registry-secret-value" in a for a in rec["argv"])

    logs = await b.api.get(f"/orgs/acme/projects/web/builds/{build['id']}/logs", b.owner)
    body = logs.json()
    assert "load build definition" in body["content"]
    assert "registry-secret-value" not in body["content"]
    assert body["complete"] is True
    more = await b.api.get(
        f"/orgs/acme/projects/web/builds/{build['id']}/logs",
        b.owner,
        params={"offset": body["next_offset"]},
    )
    assert more.json()["content"] == ""
    # Temporary build directories are removed.
    assert not list(b.workdir.glob("nimbora-build-*"))
    assert "build.start" in [
        r["action"] for r in await owner_db.fetch("SELECT action FROM audit_events")
    ]


async def test_failed_build(b: B) -> None:
    await ready_project(b, {**FASTAPI, "NIMBORA_TEST_FAIL": ""})
    build = (await b.api.post("/orgs/acme/projects/web/builds", b.owner)).json()
    done = await finish(b, build["id"])
    assert done["status"] == "failed"
    assert done["error"] == "The build failed. See the build log for details."
    logs = (await b.api.get(f"/orgs/acme/projects/web/builds/{build['id']}/logs", b.owner)).json()
    assert "did not complete successfully" in logs["content"]


async def test_cancel_and_concurrency_limit(b: B) -> None:
    await ready_project(b, {**FASTAPI, "NIMBORA_TEST_SLOW": ""})
    first = (await b.api.post("/orgs/acme/projects/web/builds", b.owner)).json()
    await wait_status(b, first["id"], "running")
    second = await b.api.post("/orgs/acme/projects/web/builds", b.owner)
    assert second.status_code == 429
    viewer = await b.api.add_member(b.owner, "acme", "viewer@example.com", "viewer")
    assert (
        await b.api.post(f"/orgs/acme/projects/web/builds/{first['id']}/cancel", viewer)
    ).status_code == 403
    assert (
        await b.api.post(f"/orgs/acme/projects/web/builds/{first['id']}/cancel", b.owner)
    ).status_code == 202
    done = await finish(b, first["id"])
    assert done["status"] == "canceled"
    assert done["error"] is None
    # The build process was actually stopped before the status changed.
    logs = (await b.api.get(f"/orgs/acme/projects/web/builds/{first['id']}/logs", b.owner)).json()
    assert "Build canceled." in logs["content"]
    assert (
        await b.api.post(f"/orgs/acme/projects/web/builds/{first['id']}/cancel", b.owner)
    ).status_code == 409
    # The slot is free again.
    assert (await b.api.post("/orgs/acme/projects/web/builds", b.owner)).status_code == 202


async def test_repository_dockerfile(b: B) -> None:
    await ready_project(
        b, {"Dockerfile": 'FROM busybox\nEXPOSE 9000\nCMD ["httpd","-f"]\n', "index.html": "x"}
    )
    build = (await b.api.post("/orgs/acme/projects/web/builds", b.owner)).json()
    done = await finish(b, build["id"])
    assert done["status"] == "succeeded", done
    assert done["spec"]["runtime"] == "docker"
    (rec,) = b.records()
    assert rec["dockerfile"].startswith("FROM busybox")


async def test_push_triggers_build(b: B) -> None:
    inst = (await connect_github(b, gh.OWN_INSTALLATION)).json()["installation"]["id"]  # type: ignore[arg-type]
    assert inst
    await b.api.request(
        "PUT", "/orgs/acme/projects/web/source/github", b.owner,
        json={"installation": inst, "repository_id": gh.REPO_ID},
    )  # fmt: skip
    det = (await b.api.post("/orgs/acme/projects/web/detections", b.owner)).json()
    await asyncio.wait_for(b.temporal.get_workflow_handle(f"detect-{det['id']}").result(), 60)
    # Not confirmed yet: a push records the commit but builds nothing.
    sha = "c" * 40
    push = {
        "ref": "refs/heads/main",
        "after": sha,
        "repository": {"id": gh.REPO_ID},
        "installation": {"id": gh.OWN_INSTALLATION},
    }
    r = await webhook(b, push)
    assert r == {"status": "processed", "builds_started": 0}
    await b.api.request(
        "PUT", f"/orgs/acme/projects/web/detections/{det['id']}/confirmed-spec", b.owner,
        json={"runtime": "static", "output_directory": "."},
    )  # fmt: skip
    assert await webhook(b, push) == {"status": "processed", "builds_started": 1}
    builds = (await b.api.get("/orgs/acme/projects/web/builds", b.owner)).json()["items"]
    assert builds[0]["trigger"] == "push"
    assert builds[0]["commit_sha"] == sha
    done = await finish(b, builds[0]["id"])
    assert done["status"] == "succeeded", done


async def test_other_orgs_cannot_see_builds(b: B) -> None:
    await ready_project(b, FASTAPI)
    build = (await b.api.post("/orgs/acme/projects/web/builds", b.owner)).json()
    await finish(b, build["id"])
    stranger = await b.api.signup("stranger@example.com")
    assert (
        await b.api.get(f"/orgs/acme/projects/web/builds/{build['id']}", stranger)
    ).status_code == 404
    assert (
        await b.api.get(f"/orgs/acme/projects/web/builds/{build['id']}/logs", stranger)
    ).status_code == 404


async def test_builds_not_configured(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    async with client_for(
        create_app(make_settings(database_url=databases.app_url, redis_url=redis_url))
    ) as client:
        api = Api(client)
        owner = await api.signup("o@example.com")
        await api.create_org(owner, "acme")
        await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
        status = (await api.get("/orgs/acme/builds-status", owner)).json()
        assert status["enabled"] is False
        assert (await api.post("/orgs/acme/projects/web/builds", owner)).status_code == 503


async def webhook(b: B, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload).encode()
    r = await b.api.post(
        "/integrations/github/webhook",
        content=body,
        headers={"x-github-event": "push", "x-github-delivery": uuid.uuid4().hex,
                 "x-hub-signature-256": sign(body), "content-type": "application/json"},
    )  # fmt: skip
    data: dict[str, Any] = r.json()
    return data
