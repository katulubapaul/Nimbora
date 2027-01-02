"""A small async client for the Nimbora API (bearer token, problem-details errors)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from nimbora_cli import __version__

TIMEOUT_SECONDS = 40.0  # logs and metrics may take up to 30 seconds on the server


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def seg(value: str) -> str:
    """One URL path segment (slugs, names, and IDs come from the user)."""
    return quote(value, safe="")


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        detail = body.get("detail") or body.get("title")
        errors = body.get("errors")
        if isinstance(errors, list) and errors:
            parts = [
                f"{'.'.join(str(x) for x in e.get('loc', [])[1:]) or 'input'}: {e.get('msg')}"
                for e in errors[:5]
                if isinstance(e, dict)
            ]
            detail = f"{detail} ({'; '.join(parts)})" if detail else "; ".join(parts)
        if isinstance(detail, str) and detail:
            return detail
    return f"The API answered HTTP {response.status_code}."


class Client:
    def __init__(
        self, base_url: str, token: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=f"{base_url.rstrip('/')}/api/v1",
            headers={
                "authorization": f"Bearer {token}",
                "user-agent": f"nimbora-cli/{__version__}",
            },
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,  # a redirect could carry the token elsewhere
            transport=transport,
        )

    async def __aenter__(self) -> Client:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    async def request(
        self, method: str, path: str, *, json: Any = None, params: dict[str, Any] | None = None
    ) -> Any:
        try:
            r = await self._http.request(
                method, path, json=json,
                params={k: v for k, v in (params or {}).items() if v is not None},
            )  # fmt: skip
        except httpx.TimeoutException as exc:
            raise ApiError(0, "The Nimbora API did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise ApiError(0, f"Could not reach the Nimbora API ({type(exc).__name__}).") from exc
        if r.status_code == 401:
            raise ApiError(401, "The token was refused. Run `nimbora login` with a valid token.")
        if 300 <= r.status_code < 400:
            raise ApiError(r.status_code, "The API answered with a redirect; check the URL.")
        if r.status_code >= 400:
            raise ApiError(r.status_code, _message(r))
        if r.status_code == 204 or not r.content:
            return None
        return r.json()

    async def get(self, path: str, **params: Any) -> Any:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, body: Any = None) -> Any:
        return await self.request("POST", path, json=body)
