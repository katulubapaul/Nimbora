"""Phase 5e: image scans with real Trivy against images in a real registry (htpasswd auth),
and the deployment gate. Needs NIMBORA_TEST_TRIVY, NIMBORA_TEST_TRIVY_CACHE (a cache with the
vulnerability database), and NIMBORA_TEST_REGISTRY."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from temporalio.testing import WorkflowEnvironment

from nimbora.core.runtime import Runtime
from nimbora.main import create_app
from nimbora.worker import build_worker
from tests.conftest import SettingsFactory, client_for
from tests.helpers import oci
from tests.helpers.registry_process import (
    PASSWORD,
    REGISTRY,
    USER,
    RegistryProcess,
    start_registry,
    stop_registry,
)
from tests.integration.conftest import Api, Databases

TRIVY = os.environ.get("NIMBORA_TEST_TRIVY")
TRIVY_CACHE = os.environ.get("NIMBORA_TEST_TRIVY_CACHE")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (TRIVY and TRIVY_CACHE and REGISTRY),
        reason="needs NIMBORA_TEST_TRIVY, NIMBORA_TEST_TRIVY_CACHE, NIMBORA_TEST_REGISTRY",
    ),
]
PROJECT = "/orgs/acme/projects/web"
ENV = f"{PROJECT}/environments/production"
# Metadata of an installed Python package with two published critical vulnerabilities
# (CVE-2020-1747, CVE-2020-14343). Trivy reads it like a real installation.
VULNERABLE = {
    "usr/local/lib/python3.12/site-packages/PyYAML-5.3.dist-info/METADATA": (
        b"Metadata-Version: 2.1\nName: PyYAML\nVersion: 5.3\n"
    )
}


@dataclass
class S:
    api: Api
    owner: str
    org_id: str
    project_id: str
    registry: RegistryProcess
    db: asyncpg.Connection
    temporal: Any
    task_queue: str

    async def build(self, *, vulnerable: bool) -> str:
        repo = f"nimbora/{self.org_id}/{self.project_id}"
        build_id = uuid.uuid4()
        digest = await asyncio.to_thread(
            oci.push_image, self.registry.url, (USER, PASSWORD), repo, build_id.hex,
            as_index=True, extra_files=VULNERABLE if vulnerable else None,
        )  # fmt: skip
        await self.db.execute(
            "INSERT INTO builds (id, org_id, project_id, status, trigger, root_directory, spec, "
            "image_ref, image_digest, log_key, log_bytes) VALUES ($1, $2, $3, 'succeeded', "
            "'manual', '', $4, $5, $6, 'unused', 0)",
            build_id, uuid.UUID(self.org_id), uuid.UUID(self.project_id),
            json.dumps({"runtime": "docker", "port": 8080}),
            f"{self.registry.host}/{repo}:{build_id.hex}", digest,
        )  # fmt: skip
        return str(build_id)

    async def scan(self, build_id: str) -> dict[str, Any]:
        r = await self.api.post(f"{PROJECT}/builds/{build_id}/scans", self.owner)
        assert r.status_code == 202, r.text
        for _ in range(1200):
            got = await self.api.get(f"{PROJECT}/builds/{build_id}/scan", self.owner)
            data: dict[str, Any] = got.json()
            if data["status"] in ("succeeded", "failed"):
                return data
            await asyncio.sleep(0.1)
        raise AssertionError("scan did not finish")


@pytest.fixture
async def s(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None,
    temporal_env: WorkflowEnvironment, owner_db: asyncpg.Connection, tmp_path: Path,
) -> AsyncIterator[S]:  # fmt: skip
    (tmp_path / "registry").mkdir()
    registry = await start_registry(tmp_path / "registry")
    settings = make_settings(
        database_url=databases.app_url, redis_url=redis_url,
        temporal_address=temporal_env.client.service_client.config.target_host,
        temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}", artifacts_dir=tmp_path / "artifacts",
        registry=registry.host, registry_insecure=True, registry_username=USER,
        registry_password=PASSWORD, trivy_path=TRIVY, trivy_cache_dir=Path(TRIVY_CACHE or "."),
        trivy_skip_db_update=True,  # the cache already holds the database (CI downloads it once)
        deploy_agent_url="http://127.0.0.1:9", deploy_agent_token="t" * 40,
    )  # fmt: skip
    runtime = Runtime.create(settings)
    try:
        async with (
            build_worker(temporal_env.client, runtime),
            client_for(create_app(settings)) as client,
        ):
            api = Api(client)
            owner = await api.signup("owner@example.com")
            org = await api.create_org(owner, "acme")
            project = (
                await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
            ).json()
            await api.post(
                f"{PROJECT}/environments", owner,
                json={"name": "production", "kind": "production", "block_critical": True},
            )  # fmt: skip
            yield S(
                api, owner, org["id"], project["id"], registry, owner_db, temporal_env.client,
                settings.temporal_task_queue,
            )  # fmt: skip
    finally:
        await runtime.close()
        await stop_registry(registry)


async def test_scans_find_critical_vulnerabilities_and_block_them(s: S) -> None:
    bad, good = await s.build(vulnerable=True), await s.build(vulnerable=False)

    # Not scanned yet: an environment that blocks critical findings refuses the release.
    r = await s.api.post(f"{ENV}/deployments", s.owner, json={"build_id": bad})
    assert r.status_code == 409
    assert "has not been scanned yet" in r.json()["detail"]

    scan = await s.scan(bad)
    assert scan["status"] == "succeeded", scan
    assert (scan["critical"], scan["trigger"]) == (2, "manual")
    ids = {f["id"] for f in scan["findings"]}
    assert {"CVE-2020-1747", "CVE-2020-14343"} <= ids
    first = scan["findings"][0]
    assert (first["severity"], first["package"], first["installed"]) == (
        "critical",
        "PyYAML",
        "5.3",
    )
    assert first["fixed"]
    assert scan["scanner_version"]
    assert scan["db_updated_at"]

    r = await s.api.post(f"{ENV}/deployments", s.owner, json={"build_id": bad})
    assert r.status_code == 409
    assert r.json()["detail"].startswith("The release's image has 2 critical vulnerabilities")

    clean = await s.scan(good)
    assert (clean["status"], clean["critical"], clean["findings"]) == ("succeeded", 0, [])
    ok = await s.api.post(f"{ENV}/deployments", s.owner, json={"build_id": good})
    assert ok.status_code == 202, ok.text

    listed = (await s.api.get(f"{PROJECT}/scans", s.owner)).json()
    assert listed["enabled"] is True
    assert {(x["build_id"], x["critical"]) for x in listed["scans"]} == {(bad, 2), (good, 0)}
    assert "findings" not in listed["scans"][0]  # summaries only

    # Turning the setting off lets the vulnerable release through.
    await s.api.patch(ENV, s.owner, json={"block_critical": False})
    await s.db.execute("UPDATE deployments SET status = 'failed'")  # free the environment
    r = await s.api.post(f"{ENV}/deployments", s.owner, json={"build_id": bad})
    assert r.status_code == 202, r.text


async def test_scan_failures_rescans_and_permissions(s: S) -> None:
    build = await s.build(vulnerable=True)
    # The image disappears from the registry: the scan fails with Trivy's reason.
    await s.db.execute(
        "UPDATE builds SET image_ref = $1 WHERE id = $2",
        f"{s.registry.host}/nimbora/{s.org_id}/{s.project_id}-gone:x",
        uuid.UUID(build),
    )
    failed = await s.scan(build)
    assert failed["status"] == "failed"
    assert failed["error"].startswith("Trivy failed")
    assert PASSWORD not in failed["error"]
    r = await s.api.post(f"{ENV}/deployments", s.owner, json={"build_id": build})
    assert "scan failed" in r.json()["detail"]

    viewer = await s.api.add_member(s.owner, "acme", "viewer@example.com", "viewer")
    assert (await s.api.get(f"{PROJECT}/builds/{build}/scan", viewer)).status_code == 200
    assert (await s.api.post(f"{PROJECT}/builds/{build}/scans", viewer)).status_code == 403
    stranger = await s.api.signup("stranger@example.com")
    assert (await s.api.get(f"{PROJECT}/scans", stranger)).status_code == 404

    # The daily schedule rescans what is live (none here), and scans after builds are
    # started by the build workflow (covered in test_builds).
    rescanned = await s.temporal.execute_workflow(
        "RescanLiveImages", id=f"rescan-{uuid.uuid4().hex[:6]}", task_queue=s.task_queue
    )
    assert rescanned == 0
    await s.db.execute(
        "INSERT INTO releases (id, org_id, project_id, environment_id, version, build_id, "
        "image_ref, image_digest, port) SELECT $1, org_id, project_id, "
        "(SELECT id FROM environments LIMIT 1), 1, id, image_ref, image_digest, 8080 "
        "FROM builds WHERE id = $2",
        uuid.uuid4(), uuid.UUID(build),
    )  # fmt: skip
    await s.db.execute(
        "INSERT INTO environment_runtime (environment_id, org_id, live_release_id) "
        "SELECT environment_id, org_id, id FROM releases"
    )
    assert (
        await s.temporal.execute_workflow(
            "RescanLiveImages", id=f"rescan-{uuid.uuid4().hex[:6]}", task_queue=s.task_queue
        )
        == 1
    )
    for _ in range(600):
        rows = await s.db.fetch(
            "SELECT status, trigger FROM image_scans WHERE trigger = 'schedule'"
        )
        if rows and rows[0]["status"] in ("succeeded", "failed"):
            break
        await asyncio.sleep(0.1)
    assert [r["trigger"] for r in rows] == ["schedule"]


async def test_scanning_off(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    settings = make_settings(
        database_url=databases.app_url, redis_url=redis_url,
        deploy_agent_url="http://127.0.0.1:9", deploy_agent_token="t" * 40,
    )  # fmt: skip
    async with client_for(create_app(settings)) as client:
        api = Api(client)
        owner = await api.signup("owner@example.com")
        await api.create_org(owner, "acme")
        await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
        assert (await api.get(f"{PROJECT}/scans", owner)).json() == {"enabled": False, "scans": []}


async def test_vulnerability_alert_on_the_live_release(s: S) -> None:
    build = await s.build(vulnerable=True)
    assert (await s.scan(build))["critical"] == 2
    await s.db.execute(
        "INSERT INTO releases (id, org_id, project_id, environment_id, version, build_id, "
        "image_ref, image_digest, port) SELECT $1, org_id, project_id, "
        "(SELECT id FROM environments LIMIT 1), 1, id, image_ref, image_digest, 8080 "
        "FROM builds WHERE id = $2",
        uuid.uuid4(), uuid.UUID(build),
    )  # fmt: skip
    await s.db.execute(
        "INSERT INTO environment_runtime (environment_id, org_id, live_release_id) "
        "SELECT environment_id, org_id, id FROM releases"
    )
    r = await s.api.post(
        f"{ENV}/alerts", s.owner, json={"name": "CVEs", "metric": "vulnerabilities", "threshold": 0}
    )
    assert r.status_code == 201, r.text
    fired = await s.temporal.execute_workflow(
        "CheckAllAlerts", id=f"alerts-{uuid.uuid4().hex[:6]}", task_queue=s.task_queue
    )
    assert fired == 1
    events = (await s.api.get(f"{ENV}/alerts", s.owner)).json()["events"]
    assert events[0]["message"].startswith(
        "Firing: CVEs on web/production: More than 0 critical vulnerabilities in the live release"
    )
