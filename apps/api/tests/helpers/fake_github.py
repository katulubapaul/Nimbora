"""A simulated GitHub API served over real HTTP on 127.0.0.1.

It checks what GitHub checks for the calls Nimbora makes: RS256 App JWTs signed by the App's
private key with the right issuer and lifetime, installation tokens, user OAuth tokens, and
client credentials. It does not prove compatibility with real GitHub; see
docs/integrations/github-app.md for the manual verification checklist.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import jwt
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

from tests.helpers.archives import Files, targz

APP_ID = 424242
CLIENT_ID = "Iv1.testclient"
CLIENT_SECRET = "test-client-secret"
WEBHOOK_SECRET = "test-webhook-secret"
GOOD_CODE = "good-oauth-code"
USER_TOKEN = "gho_testusertoken"
OWN_INSTALLATION = 111  # the signed-in GitHub user can access this one
FOREIGN_INSTALLATION = 222  # exists, but belongs to someone else
REPO_ID = 9001
REPO_FULL_NAME = "acme-gh/web"
MAIN_SHA = "a" * 40


def make_keypair() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return private, public


@dataclass
class FakeGitHub:
    public_key: str
    repo_files: Files
    requests: list[str] = field(default_factory=list)
    url: str = ""
    setup_url: str = ""  # where the simulated install page sends the browser back to

    def _check_app_jwt(self, request: Request) -> JSONResponse | None:
        auth = request.headers.get("authorization", "")
        token = auth.removeprefix("Bearer ")
        try:
            claims = jwt.decode(token, self.public_key, algorithms=["RS256"])
        except jwt.PyJWTError:
            return JSONResponse({"message": "A JSON web token could not be decoded"}, 401)
        now = time.time()
        if (
            claims.get("iss") != str(APP_ID)
            or claims["exp"] - claims["iat"] > 600
            or claims["iat"] > now
        ):
            return JSONResponse(
                {"message": "'Expiration time' claim ('exp') is too far in the future"}, 401
            )
        return None

    @staticmethod
    def _installation_from_token(request: Request) -> int | None:
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer ghs_inst_"):
            return int(auth.removeprefix("Bearer ghs_inst_"))
        return None

    def app(self) -> Starlette:
        async def record(request: Request) -> None:
            self.requests.append(f"{request.method} {request.url.path}")

        async def oauth(request: Request) -> Response:
            await record(request)
            form = await request.form()
            if form.get("client_id") != CLIENT_ID or form.get("client_secret") != CLIENT_SECRET:
                return JSONResponse({"error": "incorrect_client_credentials"})
            if form.get("code") != GOOD_CODE:
                return JSONResponse({"error": "bad_verification_code"})
            return JSONResponse({"access_token": USER_TOKEN, "token_type": "bearer"})

        async def user_installations(request: Request) -> Response:
            await record(request)
            if request.headers.get("authorization") != f"Bearer {USER_TOKEN}":
                return JSONResponse({"message": "Bad credentials"}, 401)
            return JSONResponse({"total_count": 1, "installations": [{"id": OWN_INSTALLATION}]})

        async def installation(request: Request) -> Response:
            await record(request)
            if error := self._check_app_jwt(request):
                return error
            inst = int(request.path_params["id"])
            if inst not in (OWN_INSTALLATION, FOREIGN_INSTALLATION):
                return JSONResponse({"message": "Not Found"}, 404)
            login = "acme-gh" if inst == OWN_INSTALLATION else "someone-else"
            return JSONResponse({"id": inst, "account": {"login": login, "type": "Organization"}})

        async def access_token(request: Request) -> Response:
            await record(request)
            if error := self._check_app_jwt(request):
                return error
            inst = int(request.path_params["id"])
            return JSONResponse(
                {"token": f"ghs_inst_{inst}", "expires_at": "2099-01-01T00:00:00Z"}, 201
            )

        async def repositories(request: Request) -> Response:
            await record(request)
            if self._installation_from_token(request) != OWN_INSTALLATION:
                return JSONResponse({"message": "Bad credentials"}, 401)
            return JSONResponse(
                {
                    "total_count": 1,
                    "repositories": [
                        {
                            "id": REPO_ID,
                            "full_name": REPO_FULL_NAME,
                            "default_branch": "main",
                            "private": True,
                        }
                    ],
                }
            )

        async def commit(request: Request) -> Response:
            await record(request)
            if self._installation_from_token(request) != OWN_INSTALLATION:
                return JSONResponse({"message": "Bad credentials"}, 401)
            ref = request.path_params["ref"]
            is_sha = len(ref) == 40 and all(c in "0123456789abcdef" for c in ref)
            if int(request.path_params["repo"]) != REPO_ID or (ref != "main" and not is_sha):
                return JSONResponse({"message": "No commit found"}, 404)
            sha = ref if is_sha else MAIN_SHA
            if request.headers.get("accept") != "application/vnd.github.sha":
                return JSONResponse({"sha": sha})
            return PlainTextResponse(sha)

        async def tarball(request: Request) -> Response:
            await record(request)
            if self._installation_from_token(request) != OWN_INSTALLATION:
                return JSONResponse({"message": "Bad credentials"}, 401)
            sha = request.path_params["sha"]
            return RedirectResponse(f"{self.url}/codeload/{sha}.tar.gz", status_code=302)

        async def codeload(request: Request) -> Response:
            await record(request)
            sha = request.path_params["sha"]
            data = targz(self.repo_files, root=f"acme-gh-web-{sha[:7]}")
            return Response(data, media_type="application/x-gzip")

        async def install_page(request: Request) -> Response:
            # Real GitHub shows a consent screen; the simulation approves immediately and
            # redirects to the App's Setup URL like GitHub does.
            await record(request)
            state = request.query_params.get("state", "")
            target = (
                f"{self.setup_url}?installation_id={OWN_INSTALLATION}&setup_action=install"
                f"&code={GOOD_CODE}&state={state}"
            )
            return RedirectResponse(target, status_code=302)

        return Starlette(
            routes=[
                Route("/apps/{slug}/installations/new", install_page),
                Route("/login/oauth/access_token", oauth, methods=["POST"]),
                Route("/user/installations", user_installations),
                Route("/app/installations/{id:int}", installation),
                Route("/app/installations/{id:int}/access_tokens", access_token, methods=["POST"]),
                Route("/installation/repositories", repositories),
                Route("/repositories/{repo:int}/commits/{ref:path}", commit),
                Route("/repositories/{repo:int}/tarball/{sha}", tarball),
                Route("/codeload/{sha}.tar.gz", codeload),
            ]
        )


class FakeGitHubServer:
    def __init__(self, fake: FakeGitHub) -> None:
        self.fake = fake
        self._server = uvicorn.Server(
            uvicorn.Config(
                fake.app(), host="127.0.0.1", port=0, log_level="warning", lifespan="off"
            )
        )
        self._task: asyncio.Task[Any] | None = None

    async def __aenter__(self) -> FakeGitHub:
        self._task = asyncio.create_task(self._server.serve())
        while not self._server.started:  # noqa: ASYNC110 - uvicorn exposes no startup event
            await asyncio.sleep(0.01)
        port = self._server.servers[0].sockets[0].getsockname()[1]
        self.fake.url = f"http://127.0.0.1:{port}"
        return self.fake

    async def __aexit__(self, *exc: object) -> None:
        self._server.should_exit = True
        if self._task:
            await self._task
