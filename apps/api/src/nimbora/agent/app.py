"""Deploy agent HTTP API. The only Nimbora process with access to the Docker socket.

It offers four narrow operations (deploy, route, prune, teardown), never generic container
control, and applies the policy in ``nimbora.agent.policy`` to every request.
"""

from __future__ import annotations

import asyncio
import hmac
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from nimbora.agent import policy
from nimbora.agent.caddy import Caddy, CaddyError
from nimbora.agent.docker import Docker, DockerError
from nimbora.core.config import Settings, get_settings
from nimbora.core.logging import configure_logging, get_logger

_log = get_logger("nimbora.agent")


class DeployIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org_id: uuid.UUID
    project_id: uuid.UUID
    environment_id: uuid.UUID
    deployment_id: uuid.UUID
    image: str = Field(max_length=400)
    port: int = Field(ge=1, le=65535)
    # The app's variables, secrets included, already decrypted by the worker. Never logged.
    env: dict[str, str] = Field(default_factory=dict, repr=False)


class DeployOut(BaseModel):
    container: str
    dial: str


class RouteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org_id: uuid.UUID
    hostname: str = Field(max_length=253)
    container: str = Field(max_length=120)
    port: int = Field(ge=1, le=65535)


class LogsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org_id: uuid.UUID
    container: str = Field(max_length=120)
    since: int = Field(ge=0)  # Unix time
    tail: int = Field(ge=1, le=5000)


class ContainerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org_id: uuid.UUID
    container: str = Field(max_length=120)


class PruneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keep: str | None = Field(default=None, max_length=120)


class State:
    def __init__(self, settings: Settings, docker: Docker, caddy: Caddy) -> None:
        self.settings = settings
        self.docker = docker
        self.caddy = caddy
        self.http = httpx.AsyncClient(timeout=3.0, follow_redirects=False)


def _authorize(request: Request) -> State:
    """Constant-time bearer token check for every operation except /healthz."""
    expected: bytes = request.app.state.agent_token
    header = request.headers.get("authorization", "")
    presented = header.removeprefix("Bearer ").encode()
    if not header.startswith("Bearer ") or not hmac.compare_digest(presented, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")
    st: State = request.app.state.agent
    return st


AgentState = Annotated[State, Depends(_authorize)]


def create_agent_app(
    settings: Settings | None = None,
    *,
    docker_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    token = settings.deploy_agent_token
    if token is None or len(token.get_secret_value()) < 32:
        raise RuntimeError(
            "NIMBORA_DEPLOY_AGENT_TOKEN must be set to at least 32 random characters."
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        state = State(
            settings,
            Docker(
                settings.agent_docker_socket, settings.agent_docker_api, transport=docker_transport
            ),
            Caddy(settings.agent_caddy_admin_url, settings.agent_caddy_server),
        )
        app.state.agent = state
        try:
            yield
        finally:
            await state.docker.close()
            await state.caddy.close()
            await state.http.aclose()

    app = FastAPI(
        title="Nimbora deploy agent",
        lifespan=lifespan,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
    )
    app.state.agent_token = token.get_secret_value().encode()

    @app.exception_handler(policy.PolicyError)
    async def _policy(_: Request, exc: policy.PolicyError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Say where the problem is, never echo the input: deploy bodies carry secrets.
        where = ", ".join(".".join(str(p) for p in e.get("loc", ())) for e in exc.errors())
        return JSONResponse({"error": f"Invalid request ({where})."}, status_code=422)

    @app.exception_handler(DockerError)
    async def _docker(_: Request, exc: DockerError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=502)

    @app.exception_handler(CaddyError)
    async def _caddy(_: Request, exc: CaddyError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=502)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    async def ensure_network(st: State, org_id: uuid.UUID) -> str:
        name = policy.org_network(org_id)
        if await st.docker.network(name) is None:
            await st.docker.create_network(
                name, {policy.MANAGED: "true", "nimbora.org": str(org_id)}
            )
        # The proxy and the agent join each org network; apps of different orgs never share one.
        for member in (st.settings.agent_caddy_container_name, st.settings.agent_container_name):
            await st.docker.connect(name, member)
        return name

    async def wait_healthy(st: State, container: str, dial: str) -> None:
        deadline = time.monotonic() + st.settings.agent_health_timeout_seconds
        while True:
            info = await st.docker.inspect(container)
            state = (info or {}).get("State") or {}
            if info is None or (state.get("Status") in ("exited", "dead")):
                tail = await st.docker.logs_tail(container)
                raise policy.PolicyError(
                    "The app exited during startup." + (f" Last output:\n{tail}" if tail else "")
                )
            try:
                r = await st.http.get(f"http://{dial}/")
                if r.status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                tail = await st.docker.logs_tail(container)
                raise policy.PolicyError(
                    f"The app did not answer HTTP on port {dial.rsplit(':', 1)[1]} within "
                    f"{st.settings.agent_health_timeout_seconds} seconds."
                    + (f" Last output:\n{tail}" if tail else "")
                )
            await asyncio.sleep(1)

    def dial_for(
        st: State, info: dict[str, Any] | None, container: str, network: str, port: int
    ) -> str:
        if st.settings.agent_dial_by == "ip" and info:
            nets = (info.get("NetworkSettings") or {}).get("Networks") or {}
            ip = (nets.get(network) or {}).get("IPAddress")
            if ip:
                return f"{ip}:{port}"
        return f"{container}:{port}"

    @app.post("/v1/deploy", response_model=DeployOut)
    async def deploy(body: DeployIn, st: AgentState) -> DeployOut:
        ref = policy.parse_image(st.settings, body.image, body.org_id)
        policy.check_env(body.env)
        network = await ensure_network(st, body.org_id)
        auth = None
        if st.settings.registry_username and st.settings.registry_password:
            auth = {
                "username": st.settings.registry_username,
                "password": st.settings.registry_password.get_secret_value(),
                "serveraddress": st.settings.agent_pull_registry or st.settings.registry,
            }
        await st.docker.pull(ref.pull_repository, ref.digest, auth)
        policy.check_user(await st.docker.image_user(ref.pull_ref))

        name = policy.container_name(body.deployment_id)
        await st.docker.remove(name)  # idempotent retry: start from a clean slate
        spec = policy.container_body(
            st.settings,
            image=ref.pull_ref,
            port=body.port,
            network=network,
            container_labels=policy.labels(
                body.org_id, body.project_id, body.environment_id, body.deployment_id
            ),
            env=body.env,
        )
        await st.docker.create_container(name, spec)
        try:
            await st.docker.start(name)
            info = await st.docker.inspect(name)
            dial = dial_for(st, info, name, network, body.port)
            await wait_healthy(st, name, dial)
        except BaseException:
            await st.docker.remove(name)
            raise
        _log.info("deployed", container=name)
        return DeployOut(container=name, dial=dial)

    @app.put("/v1/environments/{environment_id}/route")
    async def route(environment_id: uuid.UUID, body: RouteIn, st: AgentState) -> dict[str, str]:
        policy.check_hostname(st.settings, body.hostname)
        if not policy.is_managed_name(body.container):
            raise policy.PolicyError("Unknown container.")
        info = await st.docker.inspect(body.container)
        labels = ((info or {}).get("Config") or {}).get("Labels") or {}
        if (
            labels.get(policy.MANAGED) != "true"
            or labels.get("nimbora.org") != str(body.org_id)
            or labels.get("nimbora.environment") != str(environment_id)
        ):
            raise policy.PolicyError("Unknown container.")
        dial = dial_for(st, info, body.container, policy.org_network(body.org_id), body.port)
        await st.caddy.upsert_route(str(environment_id), body.hostname, dial)
        return {"status": "ok", "dial": dial}

    async def environment_container(
        st: State, environment_id: uuid.UUID, org_id: uuid.UUID, container: str
    ) -> str:
        """Only Nimbora's containers of this organization and environment can be read."""
        if not policy.is_managed_name(container):
            raise policy.PolicyError("Unknown container.")
        info = await st.docker.inspect(container)
        labels = ((info or {}).get("Config") or {}).get("Labels") or {}
        if (
            labels.get(policy.MANAGED) != "true"
            or labels.get("nimbora.org") != str(org_id)
            or labels.get("nimbora.environment") != str(environment_id)
        ):
            raise policy.PolicyError("Unknown container.")
        return container

    @app.post("/v1/environments/{environment_id}/logs")
    async def logs(environment_id: uuid.UUID, body: LogsIn, st: AgentState) -> dict[str, Any]:
        name = await environment_container(st, environment_id, body.org_id, body.container)
        lines = await st.docker.logs(
            name, tail=body.tail, since=body.since, max_bytes=st.settings.logs_max_bytes
        )
        return {"lines": [{"time": t, "stream": s, "message": m} for t, s, m in lines]}

    @app.post("/v1/environments/{environment_id}/stats")
    async def stats(environment_id: uuid.UUID, body: ContainerIn, st: AgentState) -> dict[str, Any]:
        name = await environment_container(st, environment_id, body.org_id, body.container)
        raw = await st.docker.stats(name)
        return {"usage": policy.usage(raw) if raw else None}

    @app.post("/v1/environments/{environment_id}/prune")
    async def prune(environment_id: uuid.UUID, body: PruneIn, st: AgentState) -> dict[str, int]:
        containers = await st.docker.list_containers(
            [f"{policy.MANAGED}=true", f"nimbora.environment={environment_id}"]
        )
        removed = 0
        for c in containers:
            names = [n.lstrip("/") for n in c.get("Names", [])]
            if body.keep and body.keep in names:
                continue
            await st.docker.remove(str(c["Id"]))
            removed += 1
        return {"removed": removed}

    @app.delete("/v1/environments/{environment_id}")
    async def teardown(environment_id: uuid.UUID, st: AgentState) -> dict[str, int]:
        await st.caddy.delete_route(str(environment_id))
        return await prune(environment_id, PruneIn(keep=None), st)

    @app.delete("/v1/containers/{name}")
    async def remove_container(name: str, st: AgentState) -> dict[str, str]:
        if not policy.is_managed_name(name):
            raise policy.PolicyError("Unknown container.")
        info = await st.docker.inspect(name)
        if (
            info is not None
            and ((info.get("Config") or {}).get("Labels") or {}).get(policy.MANAGED) == "true"
        ):
            await st.docker.remove(name)
        return {"status": "ok"}

    return app
