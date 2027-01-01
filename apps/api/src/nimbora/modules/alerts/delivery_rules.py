"""Static checks of webhook URLs, shared by the API (when saving) and the worker (when sending).
The worker also checks the resolved addresses at send time."""

from __future__ import annotations

from urllib.parse import urlsplit


def check_webhook_url(url: str, *, allow_private: bool) -> tuple[str, str, int]:
    """(scheme, host, port), or ValueError with a message safe to show (never the URL)."""
    if len(url) > 2000:
        raise ValueError("Webhook URLs are at most 2000 characters.")
    if any(c.isspace() or ord(c) < 32 for c in url):
        raise ValueError("Webhook URLs cannot contain spaces or control characters.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ValueError("This is not a valid URL.") from exc
    scheme = parts.scheme.lower()
    if scheme != "https" and not (allow_private and scheme == "http"):
        raise ValueError("Webhook URLs must use https://.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise ValueError("The URL has no host.")
    if parts.username or parts.password:
        raise ValueError("Webhook URLs cannot contain a user name or password.")
    if parts.fragment:
        raise ValueError("Webhook URLs cannot contain a #fragment.")
    return scheme, host, port or (443 if scheme == "https" else 80)
