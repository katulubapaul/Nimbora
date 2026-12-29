"""GitHub user sign-in through the instance's GitHub App (OAuth web flow with PKCE).

The user token is used only to read the GitHub user and their emails, then discarded.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from nimbora import __version__
from nimbora.core.config import Settings
from nimbora.core.logging import get_logger

_log = get_logger("nimbora.github.oauth")
_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
CALLBACK_PATH = "/auth/github/callback"


class GitHubSignInError(Exception):
    """Messages are safe to show to users."""


@dataclass(frozen=True, slots=True)
class GitHubUser:
    id: int
    login: str
    name: str | None
    verified_primary_email: str | None


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class GitHubOAuth:
    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        if not settings.github_signin_enabled:
            raise GitHubSignInError("Sign-in with GitHub is not configured on this instance.")
        self._settings = settings
        self._transport = transport

    @property
    def redirect_uri(self) -> str:
        return f"{self._settings.public_web_url}{CALLBACK_PATH}"

    def authorize_url(self, *, state: str, verifier: str) -> str:
        query = urlencode(
            {
                "client_id": self._settings.github_client_id,
                "redirect_uri": self.redirect_uri,
                "state": state,
                "code_challenge": pkce_challenge(verifier),
                "code_challenge_method": "S256",
                "allow_signup": "true",
            }
        )
        return f"{self._settings.github_web_url}/login/oauth/authorize?{query}"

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

    @staticmethod
    def _json(response: httpx.Response, what: str) -> Any:
        if response.status_code >= 400:
            _log.warning("github_oauth_error", operation=what, status=response.status_code)
            raise GitHubSignInError(f"GitHub returned an error ({what}). Try again.")
        try:
            return response.json()
        except ValueError as exc:
            raise GitHubSignInError(f"GitHub sent an unexpected response ({what}).") from exc

    async def exchange_code(self, code: str, verifier: str) -> str:
        secret = self._settings.github_client_secret
        if secret is None:  # pragma: no cover - guaranteed by github_signin_enabled
            raise GitHubSignInError("GitHub client secret is not configured.")
        async with self._client(self._settings.github_web_url) as client:
            response = await client.post(
                "/login/oauth/access_token",
                headers={"accept": "application/json"},
                data={
                    "client_id": self._settings.github_client_id,
                    "client_secret": secret.get_secret_value(),
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                    "code_verifier": verifier,
                },
            )
        data = self._json(response, "code exchange")
        token = data.get("access_token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise GitHubSignInError("GitHub did not accept the sign-in. Try again.")
        return token

    async def fetch_user(self, token: str) -> GitHubUser:
        auth = {"authorization": f"Bearer {token}"}
        async with self._client(self._settings.github_api_url) as client:
            user = self._json(await client.get("/user", headers=auth), "read user")
            emails = self._json(
                await client.get("/user/emails", headers=auth, params={"per_page": 100}),
                "read emails (the App needs the 'Email addresses' permission)",
            )
        user_id, login = (
            (user.get("id"), user.get("login")) if isinstance(user, dict) else (None, None)
        )
        if not isinstance(user_id, int) or not isinstance(login, str) or not login:
            raise GitHubSignInError("GitHub sent an unexpected user profile.")
        primary = next(
            (
                e.get("email")
                for e in (emails if isinstance(emails, list) else [])
                if isinstance(e, dict) and e.get("primary") is True and e.get("verified") is True
            ),
            None,
        )
        name = user.get("name")
        return GitHubUser(
            id=user_id,
            login=login[:100],
            name=name.strip()[:100] if isinstance(name, str) and name.strip() else None,
            verified_primary_email=primary if isinstance(primary, str) else None,
        )
