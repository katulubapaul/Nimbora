"""Static checks of an organization's AI endpoint URL, shared by the API (when saving) and the
worker (when calling). The worker also checks the resolved addresses on every call."""

from __future__ import annotations

from urllib.parse import urlsplit


def check_endpoint_url(url: str, *, allow_private: bool) -> tuple[str, str, int]:
    """(scheme, host, port), or ValueError with a message safe to show."""
    if len(url) > 500:
        raise ValueError("The endpoint URL is at most 500 characters.")
    if any(c.isspace() or ord(c) < 32 for c in url):
        raise ValueError("The endpoint URL cannot contain spaces or control characters.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ValueError("This is not a valid URL.") from exc
    scheme = parts.scheme.lower()
    if scheme != "https" and not (allow_private and scheme == "http"):
        raise ValueError("The endpoint URL must use https://.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise ValueError("The URL has no host.")
    if parts.username or parts.password:
        raise ValueError("Put the API key in its own field, not in the URL.")
    if parts.query or parts.fragment:
        raise ValueError("The endpoint URL cannot contain a query or #fragment.")
    return scheme, host, port or (443 if scheme == "https" else 80)
