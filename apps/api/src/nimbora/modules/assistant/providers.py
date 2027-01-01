"""Worker only: call the configured model provider. No tools, text in and text out."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from nimbora.core.config import Settings

MAX_TOKENS = 1024


class ProviderError(Exception):
    """Messages are safe to show (no keys, no prompt content)."""


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    provider: str
    model: str


async def _openai(settings: Settings, system: str, user: str) -> Answer:
    base = (settings.ai_openai_base_url or "").rstrip("/")
    model = settings.ai_openai_model or ""
    headers = {"content-type": "application/json"}
    if settings.ai_openai_api_key:
        headers["authorization"] = f"Bearer {settings.ai_openai_api_key.get_secret_value()}"
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": MAX_TOKENS,
        "temperature": 0.2,
    }
    try:
        async with httpx.AsyncClient(
            timeout=settings.ai_timeout_seconds, follow_redirects=False
        ) as c:
            r = await c.post(f"{base}/chat/completions", json=body, headers=headers)
    except httpx.TimeoutException as exc:
        raise ProviderError("The AI provider did not answer in time.") from exc
    except httpx.HTTPError as exc:
        raise ProviderError("The AI provider could not be reached.") from exc
    if r.status_code in (401, 403):
        raise ProviderError("The AI provider refused Nimbora's key (NIMBORA_AI_OPENAI_API_KEY).")
    if r.status_code == 429:
        raise ProviderError("The AI provider is rate limiting requests. Try again later.")
    if r.status_code >= 400:
        raise ProviderError(f"The AI provider answered HTTP {r.status_code}.")
    try:
        data: dict[str, Any] = r.json()
        text = str(data["choices"][0]["message"]["content"] or "")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ProviderError("The AI provider returned an answer Nimbora could not read.") from exc
    return Answer(text, "openai", str(data.get("model") or model)[:200])


def _bedrock_client(settings: Settings) -> Any:
    return boto3.session.Session().client(
        "bedrock-runtime", region_name=settings.ai_bedrock_region,
        config=Config(connect_timeout=5, read_timeout=settings.ai_timeout_seconds,
                      retries={"max_attempts": 3, "mode": "standard"}),
    )  # fmt: skip


def bedrock_converse(client: Any, model_id: str, system: str, user: str) -> Answer:
    try:
        out = client.converse(
            modelId=model_id,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": user}]}],
            inferenceConfig={"maxTokens": MAX_TOKENS, "temperature": 0.2},
        )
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
    return Answer(text, "bedrock", model_id[:200])


async def complete(settings: Settings, system: str, user: str) -> Answer:
    problem = settings.ai_configured
    if problem:
        raise ProviderError(problem)
    if settings.ai_provider == "openai":
        return await _openai(settings, system, user)
    client = _bedrock_client(settings)
    return await asyncio.to_thread(
        bedrock_converse, client, settings.ai_bedrock_model_id or "", system, user
    )
