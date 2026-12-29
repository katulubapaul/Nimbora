"""Minimal GitHub App client.

Installation tokens are minted per operation and never stored. URLs come only from instance
configuration; repository names and refs are validated before they appear in a path.
"""

from __future__ import annotations

import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
import jwt

from nimbora import __version__
from nimbora.core.config import Settings
from nimbora.core.logging import get_logger
from nimbora.core.paths import git_branch

_log = get_logger("nimbora.github")
_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
_SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
MAX_PAGES = 20


class GitHubError(Exception):
    """Messages are safe to show to users."""


class GitHubNotConfiguredError(GitHubError):
    pass


@dataclass(frozen=True, slots=True)
class InstallationInfo:
    id: int
    account_login: str
    account_type: str


@dataclass(frozen=True, slots=True)
class Repository:
    id: int
    full_name: str
    default_branch: str
    private: bool


def valid_ref(ref: str) -> bool:
    try:
        git_branch(ref)
    except ValueError:
        return False
    return True


class GitHubApp:
    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        if not settings.github_enabled:
            raise GitHubNotConfiguredError("GitHub is not configured on this Nimbora instance.")
        self._settings = settings
        self._transport = transport
        self.api_url = settings.github_api_url
        self.web_url = settings.github_web_url

    def _client(self, base_url: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=base_url,
            timeout=_TIMEOUT,
            transport=self._transport,
            follow_redirects=False,
            headers={
                "accept": "application/vnd.github+json",
                "x-github-api-version": "2022-11-28",
                "user-agent": f"nimbora/{__version__}",
            },
        )

    def install_url(self, state: str) -> str:
        return (
            f"{self.web_url}/apps/{self._settings.github_app_slug}/installations/new"
            f"?state={quote(state)}"
        )

    def app_jwt(self, now: int | None = None) -> str:
        now = int(time.time()) if now is None else now
        key = self._settings.github_private_key
        if key is None:  # pragma: no cover - guaranteed by github_enabled
            raise GitHubNotConfiguredError("GitHub private key is not configured.")
        payload = {"iat": now - 60, "exp": now + 540, "iss": str(self._settings.github_app_id)}
        return jwt.encode(payload, key.get_secret_value(), algorithm="RS256")

    async def _json(self, response: httpx.Response, what: str) -> Any:
        if response.status_code >= 400:
            _log.warning("github_error", operation=what, status=response.status_code)
            if response.status_code in (401, 403):
                raise GitHubError(
                    f"GitHub refused the request ({what}). Check the App's permissions."
                )
            if response.status_code == 404:
                raise GitHubError(f"GitHub could not find it ({what}).")
            raise GitHubError(f"GitHub returned an error ({what}, HTTP {response.status_code}).")
        return response.json()

    # --- user OAuth (only to verify installation access during the install flow) ----------

    async def exchange_code(self, code: str) -> str:
        secret = self._settings.github_client_secret
        if secret is None:  # pragma: no cover - guaranteed by github_enabled
            raise GitHubNotConfiguredError("GitHub client secret is not configured.")
        async with self._client(self.web_url) as client:
            response = await client.post(
                "/login/oauth/access_token",
                headers={"accept": "application/json"},
                data={
                    "client_id": self._settings.github_client_id,
                    "client_secret": secret.get_secret_value(),
                    "code": code,
                },
            )
        data = await self._json(response, "OAuth code exchange")
        token = data.get("access_token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise GitHubError("GitHub did not accept the authorization code. Try connecting again.")
        return token

    async def user_can_access_installation(self, user_token: str, installation_id: int) -> bool:
        async with self._client(self.api_url) as client:
            for page in range(1, MAX_PAGES + 1):
                response = await client.get(
                    "/user/installations",
                    params={"per_page": 100, "page": page},
                    headers={"authorization": f"Bearer {user_token}"},
                )
                data = await self._json(response, "list user installations")
                installations = data.get("installations", [])
                if any(i.get("id") == installation_id for i in installations):
                    return True
                if len(installations) < 100:
                    return False
        return False

    # --- App-level -----------------------------------------------------------------------

    async def get_installation(self, installation_id: int) -> InstallationInfo:
        async with self._client(self.api_url) as client:
            response = await client.get(
                f"/app/installations/{installation_id}",
                headers={"authorization": f"Bearer {self.app_jwt()}"},
            )
        data = await self._json(response, "get installation")
        account = data.get("account") or {}
        return InstallationInfo(
            id=int(data["id"]),
            account_login=str(account.get("login", "")),
            account_type=str(account.get("type", "")),
        )

    async def installation_token(self, installation_id: int) -> str:
        async with self._client(self.api_url) as client:
            response = await client.post(
                f"/app/installations/{installation_id}/access_tokens",
                headers={"authorization": f"Bearer {self.app_jwt()}"},
            )
        data = await self._json(response, "create installation token")
        return str(data["token"])

    # --- installation-level --------------------------------------------------------------

    async def list_repositories(self, installation_id: int) -> list[Repository]:
        token = await self.installation_token(installation_id)
        repos: list[Repository] = []
        async with self._client(self.api_url) as client:
            for page in range(1, MAX_PAGES + 1):
                response = await client.get(
                    "/installation/repositories",
                    params={"per_page": 100, "page": page},
                    headers={"authorization": f"Bearer {token}"},
                )
                data = await self._json(response, "list repositories")
                batch = data.get("repositories", [])
                repos += [
                    Repository(
                        id=int(r["id"]),
                        full_name=str(r["full_name"]),
                        default_branch=str(r.get("default_branch") or "main"),
                        private=bool(r.get("private")),
                    )
                    for r in batch
                ]
                if len(batch) < 100:
                    break
        return repos

    async def resolve_commit(self, installation_id: int, repo_id: int, ref: str) -> str:
        if not valid_ref(ref):
            raise GitHubError("Invalid branch name.")
        token = await self.installation_token(installation_id)
        async with self._client(self.api_url) as client:
            response = await client.get(
                f"/repositories/{repo_id}/commits/{quote(ref, safe='')}",
                headers={
                    "authorization": f"Bearer {token}",
                    "accept": "application/vnd.github.sha",
                },
            )
        if response.status_code >= 400:
            await self._json(response, f"resolve branch '{ref}'")
        sha = response.text.strip()
        if not _SHA_PATTERN.fullmatch(sha):
            raise GitHubError("GitHub returned an unexpected commit identifier.")
        return sha

    async def stream_tarball(
        self, installation_id: int, repo_id: int, sha: str
    ) -> AsyncIterator[bytes]:
        """Yield the tarball of ``sha``. GitHub answers with a redirect to codeload."""
        if not _SHA_PATTERN.fullmatch(sha):
            raise GitHubError("Invalid commit identifier.")
        token = await self.installation_token(installation_id)
        async with self._client(self.api_url) as client:
            response = await client.get(
                f"/repositories/{repo_id}/tarball/{sha}",
                headers={"authorization": f"Bearer {token}"},
            )
            if response.status_code not in (301, 302, 307, 308):
                await self._json(response, "download source")
                raise GitHubError("GitHub did not return a download link.")
            location = response.headers.get("location", "")
        # The redirect target is a short-lived signed URL; it needs no token. Only HTTPS is
        # followed, except plain HTTP to 127.0.0.1 when the API itself is a local test server
        # (production settings reject non-HTTPS GitHub URLs).
        local_test = self.api_url.startswith("http://127.0.0.1")
        if not (
            location.startswith("https://")
            or (local_test and location.startswith("http://127.0.0.1"))
        ):
            raise GitHubError("GitHub returned an unexpected download location.")
        async with (
            httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as dl,
            dl.stream("GET", location) as stream,
        ):
            if stream.status_code != 200:
                raise GitHubError(f"Downloading the source failed (HTTP {stream.status_code}).")
            async for chunk in stream.aiter_bytes(1024 * 1024):
                yield chunk
