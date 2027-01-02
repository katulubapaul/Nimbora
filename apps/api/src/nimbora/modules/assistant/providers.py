"""Worker only: call the configured model provider.

6a sends text and gets text back (``complete``). 6b adds tool calling (``chat``): the model may
ask for one of the tools Nimbora registers; Nimbora runs it (or refuses) and sends the result
back. The model never gets credentials or any way to act other than those tools.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import ssl
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from nimbora.core.config import Settings
from nimbora.modules.assistant.endpoint_rules import check_endpoint_url

MAX_TOKENS = 1024
MAX_TOOL_CALLS_PER_REPLY = 8


class ProviderError(Exception):
    """Messages are safe to show (no keys, no prompt content)."""


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    provider: str
    model: str


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema of the arguments (an object)


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None  # None: the model sent arguments that are not a JSON object


@dataclass(frozen=True, slots=True)
class Message:
    role: Literal["user", "assistant", "tool"]
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()  # assistant messages
    tool_call_id: str = ""  # tool messages
    is_error: bool = False  # tool messages


@dataclass(frozen=True, slots=True)
class Reply:
    text: str
    tool_calls: tuple[ToolCall, ...]
    provider: str
    model: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    """Where one model call goes: the instance's provider, or an organization's own endpoint.
    Organization endpoints are chosen by admins, so every call checks where it connects
    (public addresses only unless the instance allows private ones) and pins that address."""

    provider: Literal["bedrock", "openai"]
    model: str
    base_url: str = ""
    api_key: str | None = None
    source: Literal["instance", "organization"] = "instance"
    allow_private: bool = True
    ca_bundle: Path | None = None

    @property
    def pinned(self) -> bool:
        return self.source == "organization"


def instance_config(settings: Settings) -> ProviderConfig:
    problem = settings.ai_configured
    if problem:
        raise ProviderError(problem)
    if settings.ai_provider == "openai":
        key = settings.ai_openai_api_key
        return ProviderConfig(
            "openai", settings.ai_openai_model or "", settings.ai_openai_base_url or "",
            key.get_secret_value() if key else None,
        )  # fmt: skip
    return ProviderConfig("bedrock", settings.ai_bedrock_model_id or "")


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def _pin(config: ProviderConfig) -> tuple[str, dict[str, str], dict[str, Any]]:
    """(URL to connect to, extra headers, request extensions) for one call."""
    base = config.base_url.rstrip("/")
    if not config.pinned:
        return f"{base}/chat/completions", {}, {}
    try:
        scheme, host, port = check_endpoint_url(base, allow_private=config.allow_private)
    except ValueError as exc:
        raise ProviderError(f"The organization's AI endpoint is not allowed: {exc}") from exc
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
    except OSError as exc:
        raise ProviderError("The organization's AI endpoint does not resolve.") from exc
    addresses = sorted({str(i[4][0]) for i in infos})
    if not addresses:
        raise ProviderError("The organization's AI endpoint does not resolve.")
    if not config.allow_private and not all(_public(a) for a in addresses):
        raise ProviderError(
            "The organization's AI endpoint resolves to a private or reserved address, which "
            "this instance does not allow."
        )
    literal = f"[{addresses[0]}]" if ":" in addresses[0] else addresses[0]
    parts = urlsplit(base)
    url = f"{scheme}://{literal}:{port}{parts.path.rstrip('/')}/chat/completions"
    headers = {"host": host if parts.port is None else f"{host}:{port}"}
    return url, headers, ({"sni_hostname": host} if scheme == "https" else {})


def _verify(config: ProviderConfig) -> ssl.SSLContext | bool:
    if not config.pinned:
        return True
    ctx = ssl.create_default_context()
    if config.ca_bundle:
        ctx.load_verify_locations(cafile=str(config.ca_bundle))
    return ctx


# ---------------------------------------------------------------- OpenAI-compatible


def _openai_messages(system: str, messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        if m.role == "user":
            out.append({"role": "user", "content": m.text})
        elif m.role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.text or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.name, "arguments": json.dumps(c.arguments or {})}}
                    for c in m.tool_calls
                ]  # fmt: skip
            out.append(msg)
        else:
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.text})
    return out


def _arguments(raw: object) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def _openai(
    settings: Settings, config: ProviderConfig, system: str, messages: list[Message],
    tools: list[ToolSpec],
) -> Reply:  # fmt: skip
    model = config.model
    url, extra, extensions = await _pin(config)
    headers = {"content-type": "application/json", **extra}
    if config.api_key:
        headers["authorization"] = f"Bearer {config.api_key}"
    body: dict[str, Any] = {
        "model": model,
        "messages": _openai_messages(system, messages),
        "max_tokens": MAX_TOKENS,
        "temperature": 0.2,
    }
    if tools:
        body["tools"] = [
            {"type": "function",
             "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
            for t in tools
        ]  # fmt: skip
        body["tool_choice"] = "auto"
    try:
        async with httpx.AsyncClient(
            timeout=settings.ai_timeout_seconds,
            follow_redirects=False,
            verify=_verify(config),
            trust_env=not config.pinned,
        ) as c:
            request = c.build_request("POST", url, json=body, headers=headers)
            request.extensions.update(extensions)
            r = await c.send(request)
    except httpx.TimeoutException as exc:
        raise ProviderError("The AI provider did not answer in time.") from exc
    except httpx.HTTPError as exc:
        raise ProviderError("The AI provider could not be reached.") from exc
    if r.status_code in (401, 403):
        raise ProviderError(
            "The organization's AI endpoint refused its API key."
            if config.pinned
            else "The AI provider refused Nimbora's key (NIMBORA_AI_OPENAI_API_KEY)."
        )
    if 300 <= r.status_code < 400:
        raise ProviderError("The AI provider answered with a redirect; Nimbora does not follow it.")
    if r.status_code == 429:
        raise ProviderError("The AI provider is rate limiting requests. Try again later.")
    if r.status_code >= 400:
        raise ProviderError(f"The AI provider answered HTTP {r.status_code}.")
    try:
        data: dict[str, Any] = r.json()
        message = data["choices"][0]["message"]
        text = str(message.get("content") or "")
        calls = tuple(
            ToolCall(
                str(c.get("id") or f"call-{i}")[:64],
                str(c["function"]["name"])[:64],
                _arguments(c["function"].get("arguments")),
            )
            for i, c in enumerate((message.get("tool_calls") or [])[:MAX_TOOL_CALLS_PER_REPLY])
        )
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ProviderError("The AI provider returned an answer Nimbora could not read.") from exc
    return Reply(text, calls, "openai", str(data.get("model") or model)[:200])


# ---------------------------------------------------------------- Amazon Bedrock


def _bedrock_client(settings: Settings) -> Any:
    return boto3.session.Session().client(
        "bedrock-runtime", region_name=settings.ai_bedrock_region,
        config=Config(connect_timeout=5, read_timeout=settings.ai_timeout_seconds,
                      retries={"max_attempts": 3, "mode": "standard"}),
    )  # fmt: skip


def _bedrock_messages(messages: list[Message]) -> list[dict[str, Any]]:
    """Converse wants alternating user and assistant messages; tool results are user content
    blocks, and consecutive results go into one message."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "assistant":
            blocks: list[dict[str, Any]] = [{"text": m.text}] if m.text else []
            blocks += [
                {"toolUse": {"toolUseId": c.id, "name": c.name, "input": c.arguments or {}}}
                for c in m.tool_calls
            ]
            out.append({"role": "assistant", "content": blocks or [{"text": "(no text)"}]})
            continue
        block: dict[str, Any] = (
            {"text": m.text}
            if m.role == "user"
            else {"toolResult": {"toolUseId": m.tool_call_id, "content": [{"text": m.text}],
                                 "status": "error" if m.is_error else "success"}}
        )  # fmt: skip
        if out and out[-1]["role"] == "user":
            out[-1]["content"].append(block)
        else:
            out.append({"role": "user", "content": [block]})
    return out


def bedrock_chat(
    client: Any, model_id: str, system: str, messages: list[Message], tools: list[ToolSpec]
) -> Reply:
    params: dict[str, Any] = {
        "modelId": model_id,
        "system": [{"text": system}],
        "messages": _bedrock_messages(messages),
        "inferenceConfig": {"maxTokens": MAX_TOKENS, "temperature": 0.2},
    }
    if tools:
        params["toolConfig"] = {
            "tools": [
                {"toolSpec": {"name": t.name, "description": t.description,
                              "inputSchema": {"json": t.parameters}}}
                for t in tools
            ]
        }  # fmt: skip
    try:
        out = client.converse(**params)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in ("AccessDeniedException", "UnrecognizedClientException"):
            raise ProviderError(
                "Nimbora's AWS identity may not use this Bedrock model (model access, "
                "bedrock:InvokeModel)."
            ) from exc
        if code == "ThrottlingException":
            raise ProviderError("Bedrock is rate limiting requests. Try again later.") from exc
        raise ProviderError(f"Bedrock refused the request ({code or 'error'}).") from exc
    except BotoCoreError as exc:
        raise ProviderError("Bedrock could not be reached.") from exc
    blocks = ((out.get("output") or {}).get("message") or {}).get("content") or []
    text = "".join(str(b.get("text", "")) for b in blocks if isinstance(b, dict))
    calls = tuple(
        ToolCall(
            str(b["toolUse"].get("toolUseId") or f"call-{i}")[:64],
            str(b["toolUse"].get("name") or "")[:64],
            _arguments(b["toolUse"].get("input")),
        )
        for i, b in enumerate(blocks)
        if isinstance(b, dict) and isinstance(b.get("toolUse"), dict)
    )[:MAX_TOOL_CALLS_PER_REPLY]
    return Reply(text, calls, "bedrock", model_id[:200])


def bedrock_converse(client: Any, model_id: str, system: str, user: str) -> Answer:
    reply = bedrock_chat(client, model_id, system, [Message("user", user)], [])
    return Answer(reply.text, reply.provider, reply.model)


# ---------------------------------------------------------------- entry points


async def chat(
    settings: Settings, system: str, messages: list[Message], tools: list[ToolSpec],
    config: ProviderConfig | None = None,
) -> Reply:  # fmt: skip
    config = config or instance_config(settings)
    if config.provider == "openai":
        return await _openai(settings, config, system, messages, tools)
    client = _bedrock_client(settings)
    return await asyncio.to_thread(bedrock_chat, client, config.model, system, messages, tools)


async def complete(
    settings: Settings, system: str, user: str, config: ProviderConfig | None = None
) -> Answer:
    """Text in, text out (6a): no tools."""
    reply = await chat(settings, system, [Message("user", user)], [], config)
    return Answer(reply.text, reply.provider, reply.model)
