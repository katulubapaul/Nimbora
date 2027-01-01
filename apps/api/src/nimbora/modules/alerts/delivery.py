"""Worker only: send notifications by webhook and email.

Webhooks reach URLs chosen by users, so every send checks where it goes: HTTPS only, every
address the name resolves to must be public, and the connection goes to the address that was
checked (no second lookup an attacker could change), with no redirects.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import smtplib
import socket
import ssl
import time
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlsplit

import httpx

from nimbora.core.config import Settings
from nimbora.modules.alerts.delivery_rules import check_webhook_url

TIMEOUT_SECONDS = 5.0
MAX_RESPONSE_BYTES = 64 * 1024


class DeliveryError(Exception):
    """Messages are safe to show to the channel's owners (no URLs: they may be secrets)."""


def check_url(url: str, *, allow_private: bool) -> tuple[str, str, int]:
    try:
        return check_webhook_url(url, allow_private=allow_private)
    except ValueError as exc:
        raise DeliveryError(str(exc)) from exc


def public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def resolve(host: str, port: int, *, allow_private: bool) -> str:
    """One address to connect to; every address of the name must be acceptable."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
    except OSError as exc:
        raise DeliveryError("The webhook's host name does not resolve.") from exc
    addresses = sorted({str(info[4][0]) for info in infos})
    if not addresses:
        raise DeliveryError("The webhook's host name does not resolve.")
    if not allow_private and not all(public(a) for a in addresses):
        raise DeliveryError(
            "The webhook's host resolves to a private or reserved address, which Nimbora does "
            "not send to."
        )
    return addresses[0]


def signature(secret: bytes, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def _webhook_context(settings: Settings) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if settings.webhook_ca_bundle:
        ctx.load_verify_locations(cafile=str(settings.webhook_ca_bundle))
    return ctx


async def send_webhook(
    settings: Settings, *, url: str, secret: bytes, payload: dict[str, Any]
) -> None:
    allow_private = settings.webhook_allow_private_networks
    scheme, host, port = check_url(url, allow_private=allow_private)
    address = await resolve(host, port, allow_private=allow_private)
    parts = urlsplit(url)
    literal = f"[{address}]" if ":" in address else address
    target = f"{scheme}://{literal}:{port}{parts.path or '/'}" + (
        f"?{parts.query}" if parts.query else ""
    )
    body = json.dumps(payload, separators=(",", ":")).encode()
    stamp = str(int(time.time()))
    headers = {
        "host": host if parts.port is None else f"{host}:{port}",
        "content-type": "application/json",
        "user-agent": "Nimbora-Alerts/1",
        "x-nimbora-timestamp": stamp,
        "x-nimbora-signature": signature(secret, stamp, body),
    }
    extensions = {"sni_hostname": host} if scheme == "https" else {}
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            verify=_webhook_context(settings),
            trust_env=False,
        ) as client:
            request = client.build_request("POST", target, content=body, headers=headers)
            request.extensions.update(extensions)
            response = await client.send(request, stream=True)
            try:
                read = 0
                async for chunk in response.aiter_bytes():
                    read += len(chunk)
                    if read > MAX_RESPONSE_BYTES:
                        break
            finally:
                await response.aclose()
    except httpx.TimeoutException as exc:
        raise DeliveryError("The webhook did not answer within 5 seconds.") from exc
    except httpx.HTTPError as exc:
        raise DeliveryError(f"The webhook could not be reached ({type(exc).__name__}).") from exc
    if 300 <= response.status_code < 400:
        raise DeliveryError("The webhook answered with a redirect; Nimbora does not follow them.")
    if response.status_code >= 400:
        raise DeliveryError(f"The webhook answered HTTP {response.status_code}.")


def _smtp_context(settings: Settings) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if settings.smtp_ca_bundle:
        ctx.load_verify_locations(cafile=str(settings.smtp_ca_bundle))
    return ctx


def _send_email(settings: Settings, message: EmailMessage) -> None:
    host, port, timeout = (
        settings.smtp_host or "",
        settings.smtp_port,
        settings.smtp_timeout_seconds,
    )
    ctx = _smtp_context(settings)
    smtp: smtplib.SMTP
    if settings.smtp_security == "tls":
        smtp = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx)
    else:
        smtp = smtplib.SMTP(host, port, timeout=timeout)
    try:
        smtp.ehlo()
        if settings.smtp_security == "starttls":
            smtp.starttls(context=ctx)
            smtp.ehlo()
        if settings.smtp_username and settings.smtp_password:
            smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
        smtp.send_message(message)
    finally:
        try:
            smtp.quit()
        except smtplib.SMTPException:
            smtp.close()


async def send_email(settings: Settings, *, to: list[str], subject: str, text: str) -> None:
    if not settings.email_enabled:
        raise DeliveryError("Email is not configured on this instance (NIMBORA_SMTP_HOST).")
    if not to:
        raise DeliveryError("None of the channel's recipients is a member any more.")
    message = EmailMessage()
    message["From"] = settings.smtp_from or ""
    message["To"] = ", ".join(to)
    message["Subject"] = subject.replace("\r", " ").replace("\n", " ")[:200]
    message.set_content(text)
    try:
        await asyncio.to_thread(_send_email, settings, message)
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        raise DeliveryError(
            f"The mail server refused or could not be reached ({type(exc).__name__})."
        ) from exc
