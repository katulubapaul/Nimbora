"""A simulated Docker Engine API over a unix socket, for testing the deploy agent without Docker.

Each started "container" runs a real HTTP server on its own loopback address (127.0.1.N), so
health checks and Caddy proxying are real. Images, users, and failure modes are configurable.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as dt
import itertools
import json
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


@dataclass
class Container:
    id: str
    name: str
    body: dict[str, Any]
    ip: str
    running: bool = False
    server: asyncio.Server | None = None
    # (unix time, stream 1=stdout 2=stderr, text), like the json-file log driver keeps
    log: list[tuple[float, int, str]] = field(default_factory=list)


@dataclass
class FakeDocker:
    registry_auth: dict[str, str]
    image_users: dict[str, str] = field(default_factory=dict)  # digest -> Config.User
    broken: set[str] = field(default_factory=set)  # digests whose app never listens
    networks: dict[str, set[str]] = field(default_factory=dict)
    containers: dict[str, Container] = field(default_factory=dict)
    pulls: list[tuple[str, str]] = field(default_factory=list)
    created_bodies: list[dict[str, Any]] = field(default_factory=list)
    _ips: Any = field(default_factory=lambda: itertools.count(2))
    _ids: Any = field(default_factory=lambda: itertools.count(1))

    def _find(self, ref: str) -> Container | None:
        ref = unquote(ref)
        for c in self.containers.values():
            if ref in (c.id, c.name):
                return c
        return None

    async def _serve_app(self, c: Container) -> None:
        port = int(next(iter(c.body["ExposedPorts"])).split("/")[0])

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            with contextlib.suppress(Exception):
                head = await reader.readuntil(b"\r\n\r\n")
                line = head.split(b"\r\n", 1)[0].decode(errors="replace")
                c.log.append((time.time(), 1, f"{line} 200"))
                body = f"hello from {c.name}\n".encode()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s"
                    % (len(body), body)
                )
                await writer.drain()
            writer.close()

        c.server = await asyncio.start_server(handle, c.ip, port)

    def app(self) -> Starlette:
        async def network_get(request: Request) -> Response:
            name = request.path_params["name"]
            if name not in self.networks:
                return JSONResponse({"message": "network not found"}, 404)
            return JSONResponse({"Name": name, "Containers": {m: {} for m in self.networks[name]}})

        async def network_create(request: Request) -> Response:
            body = await request.json()
            if body["Name"] in self.networks:
                return JSONResponse({"message": "already exists"}, 409)
            self.networks[body["Name"]] = set()
            return JSONResponse({"Id": body["Name"]}, 201)

        async def network_connect(request: Request) -> Response:
            name = request.path_params["name"]
            member = (await request.json())["Container"]
            if member in self.networks.get(name, set()):
                return JSONResponse(
                    {"message": f"endpoint with name {member} already exists in network {name}"},
                    403,
                )
            self.networks.setdefault(name, set()).add(member)
            return Response(status_code=200)

        async def image_create(request: Request) -> Response:
            auth = json.loads(
                base64.urlsafe_b64decode(request.headers.get("x-registry-auth", "e30="))
            )
            if (
                auth.get("username") != self.registry_auth["username"]
                or auth.get("password") != self.registry_auth["password"]
            ):
                return Response(b'{"error":"unauthorized: authentication required"}\n', 200)
            self.pulls.append((request.query_params["fromImage"], request.query_params["tag"]))
            return Response(b'{"status":"Pulling"}\n{"status":"Digest: ok"}\n', 200)

        async def image_inspect(request: Request) -> Response:
            ref = unquote(request.path_params["ref"])
            digest = ref.rsplit("@", 1)[-1]
            return JSONResponse(
                {"Id": digest, "Config": {"User": self.image_users.get(digest, "nginx")}}
            )

        async def container_create(request: Request) -> Response:
            name = request.query_params["name"]
            # Real Docker accepts longer names, but they cannot be resolved on the network.
            assert len(name) <= 63, f"container name is not a valid DNS label: {name}"
            if self._find(name):
                return JSONResponse(
                    {"message": f"Conflict. The container name {name} is already in use"}, 409
                )
            body = await request.json()
            self.created_bodies.append(body)
            cid = f"c{next(self._ids):063d}"
            self.containers[cid] = Container(cid, name, body, f"127.0.1.{next(self._ips)}")
            return JSONResponse({"Id": cid}, 201)

        async def container_start(request: Request) -> Response:
            c = self._find(request.path_params["ref"])
            if c is None:
                return JSONResponse({"message": "no such container"}, 404)
            c.running = True
            port = next(iter(c.body["ExposedPorts"])).split("/")[0]
            if c.body["Image"].rsplit("@", 1)[-1] not in self.broken:
                c.log.append((time.time(), 1, f"listening on :{port}"))
                c.log.append((time.time(), 2, "warning: running with defaults"))
                await self._serve_app(c)
            else:
                c.log.append((time.time(), 1, "listening on nothing (simulated crash)"))
            return Response(status_code=204)

        async def container_inspect(request: Request) -> Response:
            c = self._find(request.path_params["ref"])
            if c is None:
                return JSONResponse({"message": "no such container"}, 404)
            net = c.body["HostConfig"]["NetworkMode"]
            return JSONResponse(
                {
                    "Id": c.id,
                    "Name": "/" + c.name,
                    "State": {
                        "Status": "running" if c.running else "created",
                        "Running": c.running,
                    },
                    "Config": {"Labels": c.body["Labels"], "Image": c.body["Image"]},
                    "NetworkSettings": {"Networks": {net: {"IPAddress": c.ip}}},
                }
            )

        async def container_delete(request: Request) -> Response:
            c = self._find(request.path_params["ref"])
            if c is None:
                return JSONResponse({"message": "no such container"}, 404)
            if c.server:
                c.server.close()
            del self.containers[c.id]
            return Response(status_code=204)

        async def container_list(request: Request) -> Response:
            wanted = json.loads(request.query_params.get("filters", "{}")).get("label", [])
            out = []
            for c in self.containers.values():
                labels = c.body["Labels"]
                if all(labels.get(k) == v for k, v in (w.split("=", 1) for w in wanted)):
                    out.append({"Id": c.id, "Names": ["/" + c.name], "Labels": labels})
            return JSONResponse(out)

        async def container_logs(request: Request) -> Response:
            c = self._find(request.path_params["ref"])
            if c is None:
                return JSONResponse({"message": "no such container"}, 404)
            q = request.query_params
            since = float(q.get("since", "0") or 0)
            entries = [e for e in c.log if e[0] >= since]
            tail = q.get("tail", "all")
            if tail != "all":
                entries = entries[-int(tail) :] if int(tail) else []
            out = bytearray()
            for at, stream, text in entries:
                stamp = (
                    dt.datetime.fromtimestamp(at, dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f000Z") + " "
                    if q.get("timestamps") == "true"
                    else ""
                )
                data = f"{stamp}{text}\n".encode()
                out += bytes([stream, 0, 0, 0]) + len(data).to_bytes(4, "big") + data
            return Response(bytes(out))

        async def container_stats(request: Request) -> Response:
            c = self._find(request.path_params["ref"])
            if c is None:
                return JSONResponse({"message": "no such container"}, 404)
            limit = int(c.body["HostConfig"]["Memory"])
            return JSONResponse(
                {
                    "cpu_stats": {"cpu_usage": {"total_usage": 3_000_000_000},
                                  "system_cpu_usage": 120_000_000_000, "online_cpus": 4},
                    "precpu_stats": {"cpu_usage": {"total_usage": 2_900_000_000},
                                     "system_cpu_usage": 118_000_000_000},
                    "memory_stats": {"usage": 60 * 1024 * 1024, "limit": limit,
                                     "stats": {"inactive_file": 8 * 1024 * 1024}},
                    "pids_stats": {"current": 7},
                }
            )  # fmt: skip

        p = "/v1.43"
        return Starlette(
            routes=[
                Route(f"{p}/networks/create", network_create, methods=["POST"]),
                Route(f"{p}/networks/{{name}}", network_get),
                Route(f"{p}/networks/{{name}}/connect", network_connect, methods=["POST"]),
                Route(f"{p}/images/create", image_create, methods=["POST"]),
                Route(f"{p}/images/{{ref:path}}/json", image_inspect),
                Route(f"{p}/containers/create", container_create, methods=["POST"]),
                Route(f"{p}/containers/json", container_list),
                Route(f"{p}/containers/{{ref}}/start", container_start, methods=["POST"]),
                Route(f"{p}/containers/{{ref}}/json", container_inspect),
                Route(f"{p}/containers/{{ref}}/logs", container_logs),
                Route(f"{p}/containers/{{ref}}/stats", container_stats),
                Route(f"{p}/containers/{{ref}}", container_delete, methods=["DELETE"]),
            ]
        )

    async def close(self) -> None:
        for c in self.containers.values():
            if c.server:
                c.server.close()


class FakeDockerServer:
    def __init__(self, fake: FakeDocker, socket_path: str) -> None:
        self.fake = fake
        self._server = uvicorn.Server(
            uvicorn.Config(fake.app(), uds=socket_path, log_level="warning", lifespan="off")
        )
        self._task: asyncio.Task[Any] | None = None

    async def __aenter__(self) -> FakeDocker:
        self._task = asyncio.create_task(self._server.serve())
        while not self._server.started:  # noqa: ASYNC110 - uvicorn exposes no startup event
            await asyncio.sleep(0.01)
        return self.fake

    async def __aexit__(self, *exc: object) -> None:
        await self.fake.close()
        self._server.should_exit = True
        if self._task:
            await self._task
