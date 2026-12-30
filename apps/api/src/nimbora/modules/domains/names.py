"""Which host names can be custom domains. Pure functions, unit-tested."""

from __future__ import annotations

import ipaddress
import re

MAX_PER_ENVIRONMENT = 5  # one load balancer rule holds five host values
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
# Names that belong to AWS or to Nimbora itself.
_RESERVED_SUFFIXES = (
    ".amazonaws.com", ".cloudfront.net", ".aws", ".localhost", ".local", ".internal",
    ".invalid", ".test", ".example", ".arpa",
)  # fmt: skip


class InvalidDomainNameError(ValueError):
    """Messages are safe to show."""


def normalize(raw: str, *, apps_domain: str) -> str:
    """Lowercase ASCII host name, or a clear error. International names must be punycode."""
    name = raw.strip().lower().rstrip(".")
    if not name:
        raise InvalidDomainNameError("Enter a domain name such as www.example.com.")
    if "://" in name or "/" in name or ":" in name or "@" in name:
        raise InvalidDomainNameError(
            "Enter only the host name, such as www.example.com (no scheme or path)."
        )
    if name.startswith("*"):
        raise InvalidDomainNameError("Wildcard domains are not supported. Add each name you need.")
    try:
        name.encode("ascii")
    except UnicodeEncodeError as exc:
        raise InvalidDomainNameError(
            "Use the punycode form of international names (for example xn--bcher-kva.example)."
        ) from exc
    if len(name) > 253:
        raise InvalidDomainNameError("Domain names are at most 253 characters.")
    labels = name.split(".")
    if len(labels) < 2 or not all(_LABEL.fullmatch(label) for label in labels):
        raise InvalidDomainNameError(
            "Use letters, digits, and hyphens, with at least one dot (for example app.example.com)."
        )
    if labels[-1].isdigit():
        raise InvalidDomainNameError("IP addresses cannot be custom domains.")
    try:
        ipaddress.ip_address(name)
    except ValueError:
        pass
    else:  # pragma: no cover - caught by the digit rule above
        raise InvalidDomainNameError("IP addresses cannot be custom domains.")
    apps = apps_domain.lower().strip(".")
    if name == apps or name.endswith("." + apps):
        raise InvalidDomainNameError(
            "Names under Nimbora's own apps domain are assigned automatically."
        )
    if ("." + name).endswith(_RESERVED_SUFFIXES):
        raise InvalidDomainNameError("This name belongs to AWS or is reserved and cannot be used.")
    return name
