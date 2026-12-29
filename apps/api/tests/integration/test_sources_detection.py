"""Phase 3a end to end: real Postgres, Redis, Temporal dev server + worker, simulated GitHub."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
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
from tests.helpers.archives import targz, zipped
from tests.integration.conftest import Api, Databases

pytestmark = pytest.mark.integration

NEXT_REPO = {
    "package.json": json.dumps(
        {"scripts": {"build": "next build", "start": "next start"}, "dependencies": {"next": "16"}}
    ),
    "pnpm-lock.yaml": "",
}
FASTAPI_REPO = {
    "pyproject.toml": '[project]\nname="svc"\ndependencies=["fastapi","psycopg"]\n',
    "main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
    ".env.example": "DATABASE_URL=\nSECRET_KEY=change-me\n",
}


@dataclass
class P3:
    api: Api
    fake: gh.FakeGitHub
    settings: Settings
    temporal: Client
    owner: str  # session token of the org owner


@pytest.fixture
async def p3(
    make_settings: SettingsFactory,
    databases: Databases,
    redis_url: str,
    clean_state: None,
    temporal_env: WorkflowEnvironment,
    tmp_path: Path,
) -> AsyncIterator[P3]:
    private, public = gh.make_keypair()
    fake = gh.FakeGitHub(public_key=public, repo_files=NEXT_REPO)
    async with gh.FakeGitHubServer(fake) as server:
        settings = make_settings(
            database_url=databases.app_url,
            redis_url=redis_url,
            temporal_address=temporal_env.client.service_client.config.target_host,
            temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}",
            artifacts_dir=tmp_path / "artifacts",
            upload_max_bytes=200_000,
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
                r = await api.post(
                    "/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"}
                )
                assert r.status_code == 201
                yield P3(api, server, settings, temporal_env.client, owner)
        finally:
            await runtime.close()


async def wait_for(p: P3, detection_id: str) -> dict[str, Any]:
    handle = p.temporal.get_workflow_handle(f"detect-{detection_id}")
    await asyncio.wait_for(handle.result(), timeout=60)
    r = await p.api.get(f"/orgs/acme/projects/web/detections/{detection_id}", p.owner)
    assert r.status_code == 200
    data: dict[str, Any] = r.json()
    return data


async def upload(p: P3, data: bytes, name: str = "src.tar.gz", **form: str) -> Any:
    return await p.api.post(
        "/orgs/acme/projects/web/source/upload", p.owner, files={"file": (name, data)}, data=form
    )


def sign(body: bytes, secret: str = gh.WEBHOOK_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def webhook(
    p: P3,
    event: str,
    payload: dict[str, Any],
    delivery: str | None = None,
    signature: str | None = None,
) -> Any:
    body = json.dumps(payload).encode()
    return await p.api.post(
        "/integrations/github/webhook",
        content=body,
        headers={
            "x-github-event": event,
            "x-github-delivery": delivery or uuid.uuid4().hex,
            "x-hub-signature-256": signature or sign(body),
            "content-type": "application/json",
        },
    )


async def connect_github(
    p: P3, installation_id: int = gh.OWN_INSTALLATION, token: str | None = None
) -> Any:
    start = await p.api.post("/orgs/acme/integrations/github/install", p.owner)
    assert start.status_code == 200, start.text
    url = start.json()["install_url"]
    assert url.startswith(f"{p.fake.url}/apps/nimbora-test/installations/new?state=")
    state = url.split("state=", 1)[1]
    return await p.api.post(
        "/integrations/github/callback",
        token or p.owner,
        json={"installation_id": installation_id, "code": gh.GOOD_CODE, "state": state},
    )


# --- uploads + detection --------------------------------------------------------------------


async def test_upload_detect_confirm(p3: P3, owner_db: asyncpg.Connection) -> None:
    archive = targz(FASTAPI_REPO)
    r = await upload(p3, archive, name="../../etc/svc.tar.gz")
    assert r.status_code == 201, r.text
    source = r.json()
    assert source["kind"] == "upload"
    snap = source["latest_snapshot"]
    assert snap["original_filename"] == "svc.tar.gz"
    assert snap["sha256"] == hashlib.sha256(archive).hexdigest()
    assert snap["size_bytes"] == len(archive)
    stored = Path(p3.settings.artifacts_dir).rglob("*.tar.gz")
    assert len(list(stored)) == 1

    started = await p3.api.post("/orgs/acme/projects/web/detections", p3.owner)
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "pending"
    det = await wait_for(p3, started.json()["id"])
    assert det["status"] == "succeeded", det
    spec = det["result"]
    assert (spec["runtime"], spec["framework"]) == ("python", "fastapi")
    assert spec["start_command"] == "uvicorn main:app --host 0.0.0.0 --port 8000"
    assert spec["services"] == ["postgres"]
    assert spec["env_vars"] == ["DATABASE_URL", "SECRET_KEY"]
    assert det["detector_version"]

    edited = {
        k: spec[k]
        for k in (
            "runtime",
            "framework",
            "install_command",
            "start_command",
            "port",
            "services",
            "env_vars",
        )
    }
    edited["port"] = 9000
    confirmed = await p3.api.request(
        "PUT",
        f"/orgs/acme/projects/web/detections/{det['id']}/confirmed-spec",
        p3.owner,
        json=edited,
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["confirmed_spec"]["port"] == 9000
    bad = await p3.api.request(
        "PUT", f"/orgs/acme/projects/web/detections/{det['id']}/confirmed-spec", p3.owner,
        json={**edited, "start_command": "uvicorn main:app\nrm -rf /"},
    )  # fmt: skip
    assert bad.status_code == 422

    actions = [
        r["action"] for r in await owner_db.fetch("SELECT action FROM audit_events ORDER BY id")
    ]
    assert {"source.upload", "detection.request", "detection.confirm"} <= set(actions)


async def test_zip_upload_with_root_directory(p3: P3) -> None:
    data = zipped({"services/api/go.mod": "module x\n\ngo 1.24\n", "README.md": ""})
    r = await upload(p3, data, name="src.zip", root_directory="services/api")
    assert r.status_code == 201, r.text
    det = await wait_for(
        p3, (await p3.api.post("/orgs/acme/projects/web/detections", p3.owner)).json()["id"]
    )
    assert det["result"]["runtime"] == "go"
    assert det["root_directory"] == "services/api"


async def test_missing_root_directory_fails_with_safe_message(p3: P3) -> None:
    await upload(p3, targz(FASTAPI_REPO), root_directory="nope/here")
    det = await wait_for(
        p3, (await p3.api.post("/orgs/acme/projects/web/detections", p3.owner)).json()["id"]
    )
    assert det["status"] == "failed"
    assert det["error"] == "The directory 'nope/here' does not exist in the source."
    confirm = await p3.api.request(
        "PUT", f"/orgs/acme/projects/web/detections/{det['id']}/confirmed-spec", p3.owner,
        json={"runtime": "python"},
    )  # fmt: skip
    assert confirm.status_code == 409


async def test_upload_validation(p3: P3) -> None:
    assert (await upload(p3, b"definitely not an archive")).status_code == 422
    assert (await upload(p3, targz({}, root=None))).status_code == 422
    too_big = targz({"blob.bin": os.urandom(300_000)})  # incompressible, > 200 kB limit
    assert (await upload(p3, too_big)).status_code == 413
    bad_root = await upload(p3, targz(FASTAPI_REPO), root_directory="../etc")
    assert bad_root.status_code == 422
    assert list(Path(p3.settings.artifacts_dir).rglob("*.tar.gz")) == []
    # No source yet → detection cannot start.
    assert (await p3.api.post("/orgs/acme/projects/web/detections", p3.owner)).status_code == 409


async def test_viewers_cannot_change_sources_and_other_orgs_see_nothing(p3: P3) -> None:
    await upload(p3, targz(FASTAPI_REPO))
    viewer = await p3.api.add_member(p3.owner, "acme", "viewer@example.com", "viewer")
    assert (await p3.api.get("/orgs/acme/projects/web/source", viewer)).status_code == 200
    assert (
        await upload(P3(p3.api, p3.fake, p3.settings, p3.temporal, viewer), targz(FASTAPI_REPO))
    ).status_code == 403
    assert (await p3.api.post("/orgs/acme/projects/web/detections", viewer)).status_code == 403
    stranger = await p3.api.signup("stranger@example.com")
    assert (await p3.api.get("/orgs/acme/projects/web/source", stranger)).status_code == 404
    assert (await p3.api.get("/orgs/acme/projects/web/detections", stranger)).status_code == 404


async def test_detection_needs_temporal(
    make_settings: SettingsFactory,
    databases: Databases,
    redis_url: str,
    clean_state: None,
    tmp_path: Path,
) -> None:
    settings = make_settings(
        database_url=databases.app_url, redis_url=redis_url, artifacts_dir=tmp_path,
        temporal_address="127.0.0.1:1",
    )  # fmt: skip
    async with client_for(create_app(settings)) as client:
        api = Api(client)
        owner = await api.signup("o@example.com")
        await api.create_org(owner, "acme")
        await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
        up = await api.post(
            "/orgs/acme/projects/web/source/upload",
            owner,
            files={"file": ("a.tgz", targz(FASTAPI_REPO))},
        )
        assert up.status_code == 201
        r = await api.post("/orgs/acme/projects/web/detections", owner)
        assert r.status_code == 503
        assert (await api.get("/orgs/acme/projects/web/detections", owner)).json()["items"] == []
        ready = await client.get("/readyz")
        assert ready.json()["checks"]["temporal"]["status"] == "error"


# --- GitHub --------------------------------------------------------------------------------


async def test_github_install_flow_and_hijack_protection(
    p3: P3, owner_db: asyncpg.Connection
) -> None:
    status = await p3.api.get("/orgs/acme/integrations/github", p3.owner)
    assert status.json() == {"enabled": True, "app_slug": "nimbora-test", "reason": None}

    # Claiming someone else's installation ID is refused.
    foreign = await connect_github(p3, installation_id=gh.FOREIGN_INSTALLATION)
    assert foreign.status_code == 403
    # A state started by another user is refused.
    other_admin = await p3.api.add_member(p3.owner, "acme", "admin@example.com", "admin")
    start = await p3.api.post("/orgs/acme/integrations/github/install", p3.owner)
    state = start.json()["install_url"].split("state=", 1)[1]
    stolen = await p3.api.post(
        "/integrations/github/callback", other_admin,
        json={"installation_id": gh.OWN_INSTALLATION, "code": gh.GOOD_CODE, "state": state},
    )  # fmt: skip
    assert stolen.status_code == 403
    # And states are single use.
    reused = await p3.api.post(
        "/integrations/github/callback", p3.owner,
        json={"installation_id": gh.OWN_INSTALLATION, "code": gh.GOOD_CODE, "state": state},
    )  # fmt: skip
    assert reused.status_code == 401

    linked = await connect_github(p3)
    assert linked.status_code == 200, linked.text
    assert linked.json()["org_slug"] == "acme"
    assert linked.json()["installation"]["account_login"] == "acme-gh"
    assert await owner_db.fetchval("SELECT count(*) FROM github_installations") == 1
    # Nothing token-like was persisted.
    dump = await owner_db.fetchval("SELECT string_agg(t::text, ' ') FROM github_installations t")
    assert "gho_" not in dump
    assert "ghs_" not in dump

    # A developer cannot start the install flow.
    dev = await p3.api.add_member(p3.owner, "acme", "dev@example.com", "developer")
    assert (await p3.api.post("/orgs/acme/integrations/github/install", dev)).status_code == 403


async def test_installation_cannot_be_linked_to_two_orgs(p3: P3) -> None:
    assert (await connect_github(p3)).status_code == 200
    await p3.api.create_org(p3.owner, "globex")
    start = await p3.api.post("/orgs/globex/integrations/github/install", p3.owner)
    state = start.json()["install_url"].split("state=", 1)[1]
    r = await p3.api.post(
        "/integrations/github/callback", p3.owner,
        json={"installation_id": gh.OWN_INSTALLATION, "code": gh.GOOD_CODE, "state": state},
    )  # fmt: skip
    assert r.status_code == 409


async def test_github_source_push_and_detection(p3: P3, owner_db: asyncpg.Connection) -> None:
    inst = (await connect_github(p3)).json()["installation"]["id"]
    repos = await p3.api.get(
        f"/orgs/acme/integrations/github/installations/{inst}/repositories", p3.owner
    )
    assert repos.json() == [
        {
            "id": gh.REPO_ID,
            "full_name": gh.REPO_FULL_NAME,
            "default_branch": "main",
            "private": True,
        }
    ]

    unknown = await p3.api.request(
        "PUT", "/orgs/acme/projects/web/source/github", p3.owner,
        json={"installation": inst, "repository_id": 12345},
    )  # fmt: skip
    assert unknown.status_code == 422
    bad_branch = await p3.api.request(
        "PUT", "/orgs/acme/projects/web/source/github", p3.owner,
        json={"installation": inst, "repository_id": gh.REPO_ID, "branch": "../../x"},
    )  # fmt: skip
    assert bad_branch.status_code == 422
    src = await p3.api.request(
        "PUT", "/orgs/acme/projects/web/source/github", p3.owner,
        json={"installation": inst, "repository_id": gh.REPO_ID},
    )  # fmt: skip
    assert src.status_code == 200, src.text
    assert (src.json()["repository_full_name"], src.json()["branch"]) == (gh.REPO_FULL_NAME, "main")

    push = {
        "ref": "refs/heads/main",
        "after": "b" * 40,
        "repository": {"id": gh.REPO_ID},
        "installation": {"id": gh.OWN_INSTALLATION},
    }
    assert (await webhook(p3, "push", push)).json() == {"status": "processed"}
    other_branch = {**push, "ref": "refs/heads/feature"}
    assert (await webhook(p3, "push", other_branch)).json() == {"status": "ignored"}
    source = (await p3.api.get("/orgs/acme/projects/web/source", p3.owner)).json()
    assert source["last_push_sha"] == "b" * 40

    det = await wait_for(
        p3, (await p3.api.post("/orgs/acme/projects/web/detections", p3.owner)).json()["id"]
    )
    assert det["status"] == "succeeded", det
    assert det["result"]["framework"] == "nextjs"
    assert det["snapshot"]["commit_sha"] == gh.MAIN_SHA
    assert det["snapshot"]["kind"] == "github"
    assert "GET /repositories/9001/tarball/" + gh.MAIN_SHA in p3.fake.requests


async def test_webhook_signature_replay_and_installation_events(
    p3: P3, owner_db: asyncpg.Connection
) -> None:
    payload = {"action": "suspend", "installation": {"id": gh.OWN_INSTALLATION}}
    assert (
        await webhook(p3, "installation", payload, signature="sha256=" + "0" * 64)
    ).status_code == 401
    assert (
        await webhook(p3, "installation", payload, signature=sign(b"other body"))
    ).status_code == 401
    missing = await p3.api.post("/integrations/github/webhook", content=b"{}")
    assert missing.status_code == 400

    inst = (await connect_github(p3)).json()["installation"]["id"]
    first = await webhook(p3, "installation", payload, delivery="delivery-1")
    assert first.json() == {"status": "processed"}
    assert (await webhook(p3, "installation", payload, delivery="delivery-1")).json() == {
        "status": "duplicate"
    }
    listed = (await p3.api.get("/orgs/acme/integrations/github/installations", p3.owner)).json()
    assert listed[0]["status"] == "suspended"
    repos = await p3.api.get(
        f"/orgs/acme/integrations/github/installations/{inst}/repositories", p3.owner
    )
    assert repos.status_code == 422
    events = await owner_db.fetch(
        "SELECT action, actor_type FROM audit_events WHERE action LIKE 'integration.github.%' ORDER BY id"
    )
    assert [(e["action"], e["actor_type"]) for e in events][-1] == (
        "integration.github.suspended",
        "system",
    )
    # One row: the duplicate is not stored again, and unsigned deliveries are never stored.
    assert await owner_db.fetchval("SELECT count(*) FROM webhook_deliveries") == 1


async def test_large_webhook_bodies_are_allowed_only_on_the_webhook_route(p3: P3) -> None:
    big = {"action": "noop", "padding": "x" * 2_000_000}
    assert (await webhook(p3, "ping", big)).status_code == 200
    other = await p3.api.post(
        "/orgs",
        p3.owner,
        content=json.dumps(big).encode(),
        headers={"content-type": "application/json"},
    )
    assert other.status_code == 413


async def test_github_not_configured(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    async with client_for(
        create_app(make_settings(database_url=databases.app_url, redis_url=redis_url))
    ) as client:
        api = Api(client)
        owner = await api.signup("o@example.com")
        await api.create_org(owner, "acme")
        status = (await api.get("/orgs/acme/integrations/github", owner)).json()
        assert status["enabled"] is False
        assert "not configured" in status["reason"]
        assert (await api.post("/orgs/acme/integrations/github/install", owner)).status_code == 503
        assert (
            await api.post(
                "/integrations/github/webhook",
                content=b"{}",
                headers={"x-github-event": "ping", "x-github-delivery": "1"},
            )
        ).status_code == 503


async def test_unlink_installation_and_remove_source(p3: P3) -> None:
    inst = (await connect_github(p3)).json()["installation"]["id"]
    await p3.api.request(
        "PUT", "/orgs/acme/projects/web/source/github", p3.owner,
        json={"installation": inst, "repository_id": gh.REPO_ID},
    )  # fmt: skip
    dev = await p3.api.add_member(p3.owner, "acme", "dev@example.com", "developer")
    assert (
        await p3.api.delete(f"/orgs/acme/integrations/github/installations/{inst}", dev)
    ).status_code == 403
    assert (
        await p3.api.delete(f"/orgs/acme/integrations/github/installations/{inst}", p3.owner)
    ).status_code == 204
    assert (await p3.api.get("/orgs/acme/integrations/github/installations", p3.owner)).json() == []
    # The source keeps its repository details but can no longer fetch code.
    det = await wait_for(
        p3, (await p3.api.post("/orgs/acme/projects/web/detections", p3.owner)).json()["id"]
    )
    assert det["status"] == "failed"
    assert "installation" in det["error"]
    assert (await p3.api.delete("/orgs/acme/projects/web/source", p3.owner)).status_code == 204
    assert (await p3.api.get("/orgs/acme/projects/web/source", p3.owner)).status_code == 404
