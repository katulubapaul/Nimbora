"""Minimal Docker Engine API client over the unix socket (only what the agent needs)."""

from __future__ import annotations

import base64
import json
from typing import Any
from urllib.parse import quote

import httpx


class DockerError(Exception):
    """Messages are safe to return to the worker."""


class Docker:
    def __init__(
        self, socket_path: str, api_version: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=f"http://docker/{api_version}",
            transport=transport or httpx.AsyncHTTPTransport(uds=socket_path),
            timeout=httpx.Timeout(30.0, read=600.0),
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            return await self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise DockerError("The Docker daemon is not reachable from the deploy agent.") from exc

    @staticmethod
    def _message(response: httpx.Response) -> str:
        try:
            return str(response.json().get("message", ""))[:300]
        except ValueError:
            return response.text[:300]

    # --- networks ------------------------------------------------------------------------

    async def network(self, name: str) -> dict[str, Any] | None:
        r = await self._request("GET", f"/networks/{quote(name)}")
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise DockerError(f"Inspecting network failed: {self._message(r)}")
        data: dict[str, Any] = r.json()
        return data

    async def create_network(self, name: str, labels: dict[str, str]) -> None:
        r = await self._request(
            "POST",
            "/networks/create",
            json={"Name": name, "Driver": "bridge", "Labels": labels, "CheckDuplicate": True},
        )
        if r.status_code not in (201, 409):
            raise DockerError(f"Creating network failed: {self._message(r)}")

    async def connect(self, network: str, container: str) -> None:
        r = await self._request(
            "POST", f"/networks/{quote(network)}/connect", json={"Container": container}
        )
        if r.status_code == 200:
            return
        if r.status_code in (403, 409) and "already" in self._message(r).lower():
            return
        raise DockerError(f"Connecting {container} to the app network failed: {self._message(r)}")

    # --- images --------------------------------------------------------------------------

    async def pull(self, repository: str, digest: str, auth: dict[str, str] | None) -> None:
        headers = {}
        if auth:
            headers["X-Registry-Auth"] = base64.urlsafe_b64encode(
                json.dumps(auth).encode()
            ).decode()
        r = await self._request(
            "POST",
            "/images/create",
            params={"fromImage": repository, "tag": digest},
            headers=headers,
        )
        if r.status_code != 200:
            raise DockerError(f"Pulling the image failed: {self._message(r)}")
        # Errors during a pull arrive as JSON lines inside a 200 response.
        for line in r.text.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("error"):
                raise DockerError(f"Pulling the image failed: {str(event['error'])[:300]}")

    async def image_user(self, reference: str) -> str:
        r = await self._request("GET", f"/images/{quote(reference, safe='')}/json")
        if r.status_code != 200:
            raise DockerError(f"Inspecting the image failed: {self._message(r)}")
        return str((r.json().get("Config") or {}).get("User") or "")

    # --- containers ----------------------------------------------------------------------

    async def create_container(self, name: str, body: dict[str, Any]) -> str:
        r = await self._request("POST", "/containers/create", params={"name": name}, json=body)
        if r.status_code != 201:
            raise DockerError(f"Creating the container failed: {self._message(r)}")
        return str(r.json()["Id"])

    async def start(self, container: str) -> None:
        r = await self._request("POST", f"/containers/{quote(container)}/start")
        if r.status_code not in (204, 304):
            raise DockerError(f"Starting the container failed: {self._message(r)}")

    async def inspect(self, container: str) -> dict[str, Any] | None:
        r = await self._request("GET", f"/containers/{quote(container)}/json")
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise DockerError(f"Inspecting the container failed: {self._message(r)}")
        data: dict[str, Any] = r.json()
        return data

    async def remove(self, container: str) -> None:
        r = await self._request(
            "DELETE", f"/containers/{quote(container)}", params={"force": "true"}
        )
        if r.status_code not in (204, 404):
            raise DockerError(f"Removing the container failed: {self._message(r)}")

    async def list_containers(self, labels: list[str]) -> list[dict[str, Any]]:
        r = await self._request(
            "GET",
            "/containers/json",
            params={"all": "true", "filters": json.dumps({"label": labels})},
        )
        if r.status_code != 200:
            raise DockerError(f"Listing containers failed: {self._message(r)}")
        data: list[dict[str, Any]] = r.json()
        return data

    async def logs(
        self, container: str, *, tail: int, since: int, max_bytes: int
    ) -> list[tuple[str, str, str]]:
        """(timestamp, stream, text) per line, oldest first. ``since`` is a Unix time."""
        r = await self._request(
            "GET",
            f"/containers/{quote(container)}/logs",
            params={
                "stdout": "true",
                "stderr": "true",
                "timestamps": "true",
                "tail": str(tail),
                "since": str(since),
            },
        )
        if r.status_code == 404:
            return []
        if r.status_code != 200:
            raise DockerError(f"Reading the logs failed: {self._message(r)}")
        data = r.content[-max_bytes:] if len(r.content) > max_bytes * 2 else r.content
        frames: list[tuple[str, bytes]] = []
        i = 0
        while i + 8 <= len(data) and data[i] in (0, 1, 2):
            size = int.from_bytes(data[i + 4 : i + 8], "big")
            frames.append(("stderr" if data[i] == 2 else "stdout", data[i + 8 : i + 8 + size]))
            i += 8 + size
        if not frames and data:  # TTY containers are not multiplexed
            frames = [("stdout", data)]
        out: list[tuple[str, str, str]] = []
        for stream, chunk in frames:
            for raw in chunk.decode("utf-8", errors="replace").splitlines():
                stamp, _, text = raw.partition(" ")
                out.append((stamp, stream, text))
        return out

    async def stats(self, container: str) -> dict[str, Any] | None:
        """One sample from Docker (it waits about a second to compute CPU usage)."""
        r = await self._request(
            "GET", f"/containers/{quote(container)}/stats", params={"stream": "false"}
        )
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise DockerError(f"Reading resource usage failed: {self._message(r)}")
        data: dict[str, Any] = r.json()
        return data

    async def logs_tail(self, container: str, lines: int = 30) -> str:
        r = await self._request(
            "GET",
            f"/containers/{quote(container)}/logs",
            params={"stdout": "true", "stderr": "true", "tail": str(lines)},
        )
        if r.status_code != 200:
            return ""
        # Multiplexed stream: 8-byte headers per frame. Strip them; keep printable text.
        data = r.content
        out = bytearray()
        i = 0
        while i + 8 <= len(data) and data[i] in (0, 1, 2):
            size = int.from_bytes(data[i + 4 : i + 8], "big")
            out += data[i + 8 : i + 8 + size]
            i += 8 + size
        text = (out or data).decode("utf-8", errors="replace")
        return text[-2000:]
