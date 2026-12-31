"""Worker-side client for the deploy agent."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from nimbora.core.config import Settings


class AgentError(Exception):
    """Messages are safe to show users."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class AgentClient:
    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        if not settings.deploy_agent_url or not settings.deploy_agent_token:
            raise AgentError("Deployments are not configured on this instance.", retryable=False)
        self._client = httpx.AsyncClient(
            base_url=settings.deploy_agent_url,
            headers={"authorization": f"Bearer {settings.deploy_agent_token.get_secret_value()}"},
            timeout=httpx.Timeout(30.0, read=900.0),
            transport=transport,
        )

    async def __aenter__(self) -> AgentClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    async def _call(
        self, method: str, path: str, json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            r = await self._client.request(method, path, json=json)
        except httpx.HTTPError as exc:
            raise AgentError("The deploy agent is not reachable.", retryable=True) from exc
        if r.status_code == 401:
            raise AgentError(
                "The deploy agent rejected Nimbora's token (check NIMBORA_DEPLOY_AGENT_TOKEN).",
                retryable=False,
            )
        if r.status_code >= 400:
            try:
                message = str(r.json().get("error") or r.json().get("detail"))
            except ValueError:
                message = f"HTTP {r.status_code}"
            # 422: policy or app problem (not retryable). 502: Docker/Caddy trouble (retryable).
            raise AgentError(message[:2000], retryable=r.status_code >= 500)
        data: dict[str, Any] = r.json()
        return data

    async def deploy(
        self,
        *,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        environment_id: uuid.UUID,
        deployment_id: uuid.UUID,
        image: str,
        port: int,
        env: dict[str, str] | None = None,
    ) -> str:
        data = await self._call(
            "POST",
            "/v1/deploy",
            {
                "org_id": str(org_id),
                "project_id": str(project_id),
                "environment_id": str(environment_id),
                "deployment_id": str(deployment_id),
                "image": image,
                "port": port,
                "env": env or {},
            },
        )
        return str(data["container"])

    async def route(
        self,
        *,
        org_id: uuid.UUID,
        environment_id: uuid.UUID,
        hostname: str,
        container: str,
        port: int,
    ) -> None:
        await self._call(
            "PUT",
            f"/v1/environments/{environment_id}/route",
            {"org_id": str(org_id), "hostname": hostname, "container": container, "port": port},
        )

    async def prune(self, environment_id: uuid.UUID, keep: str | None) -> int:
        return int(
            (await self._call("POST", f"/v1/environments/{environment_id}/prune", {"keep": keep}))[
                "removed"
            ]
        )

    async def logs(
        self, *, org_id: uuid.UUID, environment_id: uuid.UUID, container: str, since: int,
        tail: int,
    ) -> list[dict[str, str]]:  # fmt: skip
        data = await self._call(
            "POST",
            f"/v1/environments/{environment_id}/logs",
            {"org_id": str(org_id), "container": container, "since": since, "tail": tail},
        )
        return list(data["lines"])

    async def stats(
        self, *, org_id: uuid.UUID, environment_id: uuid.UUID, container: str
    ) -> dict[str, object] | None:
        data = await self._call(
            "POST",
            f"/v1/environments/{environment_id}/stats",
            {"org_id": str(org_id), "container": container},
        )
        usage: dict[str, object] | None = data.get("usage")
        return usage

    async def remove(self, container: str) -> None:
        await self._call("DELETE", f"/v1/containers/{container}")

    async def teardown(self, environment_id: uuid.UUID) -> None:
        await self._call("DELETE", f"/v1/environments/{environment_id}")
