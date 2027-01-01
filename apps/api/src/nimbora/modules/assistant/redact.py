"""Remove secrets from text before it goes to a model provider. Best effort for unknown formats:
known values are removed exactly, common secret shapes by pattern."""

from __future__ import annotations

import re
from collections.abc import Iterable

MARK = "[redacted]"
_MIN_KNOWN = 4  # shorter values would blank out ordinary words

_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[A-Z0-9]{16}\b"),  # AWS access key IDs
    re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"),  # Stripe-style keys
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),  # Slack tokens
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),  # JWTs
    re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]+(@)"),  # user:password@ in URLs
    re.compile(  # key=value and key: value for secret-looking keys
        r"(?i)\b([A-Za-z0-9_.-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key"
        r"|private[_-]?key|credential)[A-Za-z0-9_.-]*\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
    ),
    re.compile(r"\b[A-Fa-f0-9]{40,}\b"),  # long hex (keys, not 40-char commit SHAs below)
    re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])"),  # long base64
]
_SHA = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")  # git commits and image digests are fine


def _sub(pattern: re.Pattern[str], text: str) -> tuple[str, int]:
    count = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal count
        whole = m.group(0)
        if _SHA.match(whole) or whole.startswith("sha256:"):
            return whole
        count += 1
        if pattern.groups >= 2 and m.group(2) is not None and m.group(1) is not None:
            if whole.endswith("@"):  # URL credentials: keep scheme, user, and host
                return f"{m.group(1)}{MARK}{m.group(2)}"
            return f"{m.group(1)}{MARK}"
        if pattern.groups == 1 and m.group(1):
            return f"{m.group(1)} {MARK}"
        return MARK

    return pattern.sub(repl, text), count


def redact(text: str, known: Iterable[str] = ()) -> tuple[str, int]:
    """(text without secrets, how many were removed)."""
    total = 0
    for value in sorted({v for v in known if len(v) >= _MIN_KNOWN}, key=len, reverse=True):
        if value in text:
            total += text.count(value)
            text = text.replace(value, MARK)
    for pattern in _PATTERNS:
        text, n = _sub(pattern, text)
        total += n
    return text, total
