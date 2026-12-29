"""Route management through the Caddy admin API (one route per environment, by @id)."""

from __future__ import annotations

from typing import Any

import httpx


class CaddyError(Exception):
    pass


class Caddy:
    def __init__(
        self, admin_url: str, server: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._server = server
        self._client = httpx.AsyncClient(
            base_url=admin_url.rstrip("/"), transport=transport, timeout=10.0
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            return await self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise CaddyError("The reverse proxy (Caddy) admin API is not reachable.") from exc

    @staticmethod
    def route_id(environment_id: str) -> str:
        return f"env-{environment_id}"

    async def upsert_route(self, environment_id: str, hostname: str, dial: str) -> None:
        rid = self.route_id(environment_id)
        route = {
            "@id": rid,
            "match": [{"host": [hostname]}],
            "handle": [{"handler": "reverse_proxy", "upstreams": [{"dial": dial}]}],
            "terminal": True,
        }
        existing = await self._req("GET", f"/id/{rid}")
        if existing.status_code == 200:
            r = await self._req("PATCH", f"/id/{rid}", json=route)
        else:
            # Insert at the front so the catch-all "not deployed" route stays last.
            r = await self._req(
                "PUT", f"/config/apps/http/servers/{self._server}/routes/0", json=route
            )
        if r.status_code != 200:
            raise CaddyError(f"Updating the proxy route failed: {r.text[:300]}")

    async def delete_route(self, environment_id: str) -> None:
        r = await self._req("DELETE", f"/id/{self.route_id(environment_id)}")
        if r.status_code not in (200, 404) and "unknown object ID" not in r.text:
            raise CaddyError(f"Removing the proxy route failed: {r.text[:300]}")

    async def route_dial(self, environment_id: str) -> str | None:
        r = await self._req("GET", f"/id/{self.route_id(environment_id)}")
        if r.status_code != 200:
            return None
        try:
            return str(r.json()["handle"][0]["upstreams"][0]["dial"])
        except (KeyError, IndexError, ValueError):
            return None


def base_config(admin_listen: str, origins: list[str], listen: str, server: str) -> dict[str, Any]:
    """Initial Caddy JSON config (used in Compose and tests)."""
    return {
        "admin": {"listen": admin_listen, "origins": origins},
        "apps": {
            "http": {
                "servers": {
                    server: {
                        "listen": [listen],
                        "automatic_https": {"disable": True},
                        "routes": [
                            {
                                "handle": [
                                    {
                                        "handler": "static_response",
                                        "status_code": 404,
                                        "body": "No app is deployed at this address.\n",
                                    }
                                ]
                            }
                        ],
                    }
                }
            }
        },
    }
