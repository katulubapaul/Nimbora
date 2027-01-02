"""Where the CLI keeps its URL, token, and default organization.

The token is stored in a file only the user can read (mode 0600, created that way, never
widened). ``NIMBORA_URL``, ``NIMBORA_TOKEN``, and ``NIMBORA_ORG`` override the file, so CI jobs
need no file at all. The token is never taken as a command-line argument: those end up in shell
history and process listings.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class ConfigError(Exception):
    """Messages are safe to print (never the token)."""


@dataclass(frozen=True)
class Config:
    url: str | None = None
    token: str | None = None
    org: str | None = None
    allow_http: bool = False  # the user passed --allow-http at login (remote plain http)


def path(env: Mapping[str, str]) -> Path:
    if env.get("NIMBORA_CONFIG"):
        return Path(env["NIMBORA_CONFIG"])
    base = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else Path.home() / ".config"
    return base / "nimbora" / "config.json"


def check_url(url: str, *, allow_http: bool) -> str:
    """The normalized base URL (no trailing slash), or ConfigError."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ConfigError("Use the Nimbora URL, for example https://nimbora.example.com.")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError("The URL cannot contain a user name, password, query, or #fragment.")
    if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS and not allow_http:
        raise ConfigError(
            "Refusing to send a token over plain http to a remote host. Use https, or pass "
            "--allow-http if you really mean it."
        )
    return url.strip().rstrip("/")


def load(env: Mapping[str, str]) -> Config:
    data: dict[str, str] = {}
    file = path(env)
    if file.exists():
        mode = file.stat().st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise ConfigError(f"{file} can be read by other users. Run: chmod 600 {file}")
        try:
            raw = json.loads(file.read_text())
        except (OSError, ValueError) as exc:
            raise ConfigError(f"{file} is not valid JSON.") from exc
        if isinstance(raw, dict):
            data = {k: v for k, v in raw.items() if isinstance(v, str)}
    return Config(
        url=env.get("NIMBORA_URL") or data.get("url"),
        token=env.get("NIMBORA_TOKEN") or data.get("token"),
        org=env.get("NIMBORA_ORG") or data.get("org"),
        allow_http=env.get("NIMBORA_ALLOW_HTTP") == "1" or data.get("allow_http") == "true",
    )


def save(env: Mapping[str, str], config: Config) -> Path:
    file = path(env)
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    pairs = (("url", config.url), ("token", config.token), ("org", config.org),
             ("allow_http", "true" if config.allow_http else None))  # fmt: skip
    data = {k: v for k, v in pairs if v}
    tmp = file.with_name(f".{file.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(tmp, 0o600)
    tmp.replace(file)
    return file
