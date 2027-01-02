"""Fixtures shared by the ECS and database tests (loaded from conftest)."""

from __future__ import annotations

import asyncio
import os
import ssl
import threading
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import httpx
import pytest
from temporalio.testing import WorkflowEnvironment

from nimbora.core.runtime import Runtime
from nimbora.main import create_app
from nimbora.modules.providers.aws.templates import state_bucket_name
from nimbora.worker import build_worker
from tests.conftest import SettingsFactory, client_for
from tests.helpers.caddy_process import free_port
from tests.helpers.fake_llm import FakeLlm
from tests.helpers.moto_tls import TlsMotoServer, make_ca_and_cert
from tests.helpers.registry_process import PASSWORD, USER, start_registry, stop_registry
from tests.integration.conftest import Api, Databases
from tests.integration.test_ecs_deployments import (
    ACCOUNT,
    MIRROR,
    PLUGIN_CACHE,
    REGION,
    ROLE,
    TOFU,
    E,
    Rollouts,
    aws,
)

SMTP_PORT = free_port()  # alert tests run a local SMTP server here (tests.helpers.receivers)


@pytest.fixture(scope="session")
def moto_ca(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, Path]:
    return make_ca_and_cert(tmp_path_factory.mktemp("moto-tls"))


@pytest.fixture(scope="module")
def moto_url(moto_ca: tuple[Path, Path, Path]) -> Iterator[str]:
    _ca, cert, key = moto_ca
    server = TlsMotoServer(free_port(), cert, key)
    server.start()
    yield f"https://127.0.0.1:{server.port}"
    server.stop()


@pytest.fixture
async def e(
    make_settings: SettingsFactory,
    databases: Databases,
    redis_url: str,
    clean_state: None,
    temporal_env: WorkflowEnvironment,
    owner_db: asyncpg.Connection,
    moto_url: str,
    moto_ca: tuple[Path, Path, Path],
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[E]:
    for key, value in {
        "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_CONFIG_FILE": os.devnull,
        "AWS_EC2_METADATA_DISABLED": "true",
    }.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    ca_bundle = moto_ca[0]
    monkeypatch.setenv("AWS_CA_BUNDLE", str(ca_bundle))  # test-side boto3 clients
    async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=str(ca_bundle))) as http:
        (await http.post(f"{moto_url}/moto-api/reset")).raise_for_status()
    (tmp_path / "registry").mkdir()
    registry = await start_registry(tmp_path / "registry")
    rollouts = Rollouts()
    controller = threading.Thread(target=rollouts.run, daemon=True)
    controller.start()
    llm = FakeLlm()
    await llm.__aenter__()
    settings = make_settings(
        database_url=databases.app_url, redis_url=redis_url,
        temporal_address=temporal_env.client.service_client.config.target_host,
        temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}",
        artifacts_dir=tmp_path / "artifacts",
        registry=registry.host, registry_insecure=True, registry_username=USER,
        registry_password=PASSWORD,
        aws_principal_arn="arn:aws:iam::111111111111:role/nimbora-worker",
        aws_endpoint_url=moto_url, aws_ca_bundle=ca_bundle, tofu_path=TOFU, tofu_mirror_dir=Path(MIRROR or "/nonexistent"),
        tofu_plugin_cache_dir=Path(PLUGIN_CACHE) if PLUGIN_CACHE else tmp_path_factory.getbasetemp() / "tofu-cache",
        infra_work_dir=tmp_path / "infra-work",
        ecs_poll_seconds=0.2, ecs_rollout_timeout_seconds=60, certificate_poll_seconds=1,
        smtp_host="localhost", smtp_port=SMTP_PORT, smtp_from="alerts@nimbora.test",
        smtp_username="nimbora", smtp_password="smtp-pass", smtp_ca_bundle=ca_bundle,
        ai_provider="openai", ai_openai_base_url=llm.base_url, ai_openai_model="test-model",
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
                "/orgs/acme/projects/web/environments",
                owner,
                json={"name": "production", "kind": "production"},
            )
            r = await api.post(
                "/orgs/acme/cloud/connections",
                owner,
                json={"name": "prod", "default_region": REGION},
            )
            cid = r.json()["id"]
            await api.patch(f"/orgs/acme/cloud/connections/{cid}", owner, json={"role_arn": ROLE})
            # Verification is covered with the simulated STS; moto does not evaluate trust policies.
            await owner_db.execute(
                "UPDATE cloud_connections SET status = 'verified', template_version = '4e-1', "
                "verified_at = now() WHERE id = $1",
                uuid.UUID(cid),
            )
            await asyncio.to_thread(
                aws(moto_url, "s3").create_bucket, Bucket=state_bucket_name(ACCOUNT, uuid.UUID(cid)),
                CreateBucketConfiguration={"LocationConstraint": REGION},
            )  # fmt: skip
            env = E(
                api, owner, org["id"], project["id"], cid, registry, moto_url, owner_db, rollouts,
                temporal_env.client, settings.temporal_task_queue, llm,
            )  # fmt: skip
            await env.run_plan(
                "/orgs/acme/infra/network-plans",
                {"connection_id": cid, "region": REGION, "load_balancer": True},
            )
            yield env
    finally:
        rollouts.stop.set()
        await llm.__aexit__()
        await runtime.close()
        await stop_registry(registry)
