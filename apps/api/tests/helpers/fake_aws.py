"""A simulated AWS STS served over real HTTP on 127.0.0.1.

It speaks the STS query protocol that boto3 uses (form POST, XML responses) and checks what AWS
checks for the calls Nimbora makes:

- every request is SigV4-signed with a known access key and its secret (and, for temporary
  credentials, the matching session token);
- ``AssumeRole`` is allowed only if the role's trust policy has an Allow statement for
  ``sts:AssumeRole`` whose principal matches the caller and whose ``StringEquals`` conditions
  (``sts:ExternalId``) all hold; Deny statements win; unknown condition operators never match;
- session names and durations are validated.

It does not prove compatibility with real AWS; see docs/integrations/aws.md for the manual
checklist.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape

import uvicorn
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

NS = "https://sts.amazonaws.com/doc/2011-06-15/"
NIMBORA_ACCOUNT = "111111111111"
NIMBORA_ARN = f"arn:aws:iam::{NIMBORA_ACCOUNT}:role/nimbora-worker"
NIMBORA_KEY = "AKIANIMBORATESTKEY01"
NIMBORA_SECRET = "nimbora-test-secret-access-key-0123456789"
CUSTOMER_ACCOUNT = "222222222222"
_AUTH = re.compile(
    r"^AWS4-HMAC-SHA256 Credential=(?P<key>[^/]+)/(?P<date>\d{8})/(?P<region>[^/]+)/sts/aws4_request, "
    r"SignedHeaders=(?P<headers>[^,]+), Signature=(?P<sig>[0-9a-f]{64})$"
)
_SESSION_NAME = re.compile(r"^[\w+=,.@-]{2,64}$")


@dataclass
class Principal:
    secret: str
    arn: str  # role ARN for roles, assumed-role ARN for sessions
    account: str
    session_token: str | None = None
    role_arn: str | None = None  # for sessions: the role they came from


@dataclass
class FakeSTS:
    roles: dict[str, dict[str, Any]] = field(default_factory=dict)  # role ARN -> trust policy
    principals: dict[str, Principal] = field(
        default_factory=lambda: {
            NIMBORA_KEY: Principal(NIMBORA_SECRET, NIMBORA_ARN, NIMBORA_ACCOUNT)
        }
    )
    calls: list[str] = field(default_factory=list)
    throttle: bool = False  # answer every call with Throttling (transient)
    url: str = ""

    # --- trust policy evaluation ---------------------------------------------------------

    @staticmethod
    def _as_list(value: Any) -> list[Any]:
        return value if isinstance(value, list) else [value]

    def _principal_matches(self, stmt: dict[str, Any], caller: Principal) -> bool:
        principal = stmt.get("Principal", {})
        if principal == "*":
            return True
        for value in self._as_list(principal.get("AWS", [])) if isinstance(principal, dict) else []:
            if value in ("*", f"arn:aws:iam::{caller.account}:root", caller.account):
                return True
            if value in (caller.arn, caller.role_arn):
                return True
        return False

    def _conditions_hold(self, stmt: dict[str, Any], context: dict[str, str]) -> bool:
        for operator, checks in stmt.get("Condition", {}).items():
            if operator != "StringEquals":
                return False  # unsupported operators never match (fail closed)
            for key, expected in checks.items():
                if context.get(key) not in self._as_list(expected):
                    return False
        return True

    def _allowed(self, policy: dict[str, Any], caller: Principal, context: dict[str, str]) -> bool:
        allowed = False
        for stmt in self._as_list(policy.get("Statement", [])):
            actions = self._as_list(stmt.get("Action", []))
            if not ({"sts:AssumeRole", "sts:*", "*"} & set(actions)):
                continue
            if not self._principal_matches(stmt, caller) or not self._conditions_hold(
                stmt, context
            ):
                continue
            if stmt.get("Effect") == "Deny":
                return False
            if stmt.get("Effect") == "Allow":
                allowed = True
        return allowed

    # --- protocol ------------------------------------------------------------------------

    @staticmethod
    def _xml(action: str, result: str) -> Response:
        body = (
            f'<{action}Response xmlns="{NS}"><{action}Result>{result}</{action}Result>'
            f"<ResponseMetadata><RequestId>{secrets.token_hex(8)}</RequestId></ResponseMetadata>"
            f"</{action}Response>"
        )
        return Response(body, media_type="text/xml")

    @staticmethod
    def _error(status: int, code: str, message: str) -> Response:
        body = (
            f'<ErrorResponse xmlns="{NS}"><Error><Type>Sender</Type><Code>{code}</Code>'
            f"<Message>{escape(message)}</Message></Error>"
            f"<RequestId>{secrets.token_hex(8)}</RequestId></ErrorResponse>"
        )
        return Response(body, status_code=status, media_type="text/xml")

    async def _caller(self, request: Request, body: bytes) -> Principal | None:
        match = _AUTH.match(request.headers.get("authorization", ""))
        if match is None:
            return None
        principal = self.principals.get(match["key"])
        if principal is None:
            return None
        if principal.session_token is not None and (
            request.headers.get("x-amz-security-token") != principal.session_token
        ):
            return None
        signed = match["headers"].split(";")
        aws_request = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=body,
            headers={h: request.headers[h] for h in signed if h in request.headers},
        )
        aws_request.context["timestamp"] = request.headers.get("x-amz-date", "")
        auth = SigV4Auth(
            Credentials(match["key"], principal.secret, principal.session_token),
            "sts",
            match["region"],
        )
        expected = auth.signature(
            auth.string_to_sign(aws_request, auth.canonical_request(aws_request)), aws_request
        )
        return principal if secrets.compare_digest(expected, match["sig"]) else None

    def app(self) -> Starlette:
        async def handle(request: Request) -> Response:
            body = await request.body()
            form = dict(parse_qsl(body.decode()))
            action = form.get("Action", "")
            self.calls.append(action + (" external_id" if "ExternalId" in form else ""))
            if self.throttle:
                return self._error(400, "Throttling", "Rate exceeded")
            caller = await self._caller(request, body)
            if caller is None:
                return self._error(
                    403,
                    "SignatureDoesNotMatch",
                    "The request signature we calculated does not match.",
                )
            if action == "GetCallerIdentity":
                user_id = secrets.token_hex(8).upper()
                return self._xml(
                    action,
                    f"<Arn>{caller.arn}</Arn><UserId>{user_id}</UserId><Account>{caller.account}</Account>",
                )
            if action != "AssumeRole":
                return self._error(400, "InvalidAction", f"Could not find operation {action}")
            return self._assume_role(form, caller)

        return Starlette(routes=[Route("/", handle, methods=["POST"])])

    def _assume_role(self, form: dict[str, str], caller: Principal) -> Response:
        role_arn, session = form.get("RoleArn", ""), form.get("RoleSessionName", "")
        if not _SESSION_NAME.fullmatch(session):
            return self._error(400, "ValidationError", "Invalid RoleSessionName")
        duration = int(form.get("DurationSeconds", "3600"))
        if not 900 <= duration <= 3600:
            return self._error(400, "ValidationError", "DurationSeconds out of range")
        policy = self.roles.get(role_arn)
        context = {"sts:ExternalId": form["ExternalId"]} if "ExternalId" in form else {}
        if policy is None or not self._allowed(policy, caller, context):
            return self._error(
                403,
                "AccessDenied",
                f"User: {caller.arn} is not authorized to perform: sts:AssumeRole on resource: {role_arn}",
            )
        account = role_arn.split(":")[4]
        name = role_arn.rsplit("/", 1)[1]
        key = "ASIA" + secrets.token_hex(8).upper()
        secret, token = secrets.token_urlsafe(30), secrets.token_urlsafe(60)
        arn = f"arn:aws:sts::{account}:assumed-role/{name}/{session}"
        self.principals[key] = Principal(secret, arn, account, token, role_arn)
        expires = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + duration))
        return self._xml(
            "AssumeRole",
            f"<AssumedRoleUser><AssumedRoleId>AROA{secrets.token_hex(6).upper()}:{session}</AssumedRoleId>"
            f"<Arn>{arn}</Arn></AssumedRoleUser>"
            f"<Credentials><AccessKeyId>{key}</AccessKeyId><SecretAccessKey>{secret}</SecretAccessKey>"
            f"<SessionToken>{token}</SessionToken><Expiration>{expires}</Expiration></Credentials>",
        )


class FakeSTSServer:
    def __init__(self, fake: FakeSTS) -> None:
        self.fake = fake
        self._server = uvicorn.Server(
            uvicorn.Config(
                fake.app(), host="127.0.0.1", port=0, log_level="warning", lifespan="off"
            )
        )
        self._task: asyncio.Task[Any] | None = None

    async def __aenter__(self) -> FakeSTS:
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


def nimbora_credentials_env() -> dict[str, str]:
    """Environment for boto3's default chain: Nimbora's own (simulated) credentials only."""
    return {
        "AWS_ACCESS_KEY_ID": NIMBORA_KEY,
        "AWS_SECRET_ACCESS_KEY": NIMBORA_SECRET,
        "AWS_SHARED_CREDENTIALS_FILE": "/nonexistent",
        "AWS_CONFIG_FILE": "/nonexistent",
        "AWS_EC2_METADATA_DISABLED": "true",
    }
