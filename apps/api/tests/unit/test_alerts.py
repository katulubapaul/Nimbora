"""Alert rule decisions and notification delivery (real SMTP and HTTPS receivers on loopback)."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nimbora.core.config import Settings
from nimbora.modules.alerts import delivery
from nimbora.modules.alerts.delivery_rules import check_webhook_url
from nimbora.modules.alerts.rules import SUPPORTED, decide, describe
from tests.helpers.moto_tls import make_ca_and_cert
from tests.helpers.receivers import SmtpServer, WebhookServer

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


def d(**kw: object):  # type: ignore[no-untyped-def]
    base: dict[str, object] = {
        "metric": "cpu", "value": 50.0, "threshold": 80.0, "minutes": 5, "state": "ok",
        "breach_since": None, "now": NOW, "aggregated": False,
    }  # fmt: skip
    return decide(**{**base, **kw})  # type: ignore[arg-type]


def test_samples_must_breach_for_the_whole_duration() -> None:
    assert d().transition is None
    first = d(value=90.0)
    assert (first.state, first.breach_since, first.transition) == ("ok", NOW, None)
    early = d(value=90.0, breach_since=NOW - timedelta(minutes=4))
    assert early.transition is None
    fires = d(value=90.0, breach_since=NOW - timedelta(minutes=5))
    assert (fires.state, fires.transition) == ("firing", "firing")
    again = d(value=95.0, state="firing", breach_since=NOW - timedelta(minutes=9))
    assert again.transition is None  # notified once, not every check
    resolved = d(value=10.0, state="firing", breach_since=NOW - timedelta(minutes=9))
    assert (resolved.state, resolved.breach_since, resolved.transition) == ("ok", None, "resolved")
    # Checks run every minute; one that comes a moment early still counts the whole minute.
    jitter = d(value=90.0, minutes=1, breach_since=NOW - timedelta(seconds=59.9),
               slack=timedelta(seconds=30))  # fmt: skip
    assert jitter.transition == "firing"
    assert d(value=90.0, minutes=1, breach_since=NOW - timedelta(seconds=20),
             slack=timedelta(seconds=30)).transition is None  # fmt: skip
    blip = d(value=10.0, breach_since=NOW - timedelta(minutes=2))
    assert (blip.breach_since, blip.transition) == (None, None)  # a dip restarts the clock


def test_aggregated_values_fire_at_once_and_missing_data_changes_nothing() -> None:
    assert d(value=90.0, aggregated=True).transition == "firing"
    for state in ("ok", "firing"):
        assert d(value=None, state=state).state == state
        assert d(value=None, state=state).transition is None
    assert d(metric="down", value=1.0, threshold=0, aggregated=True).transition == "firing"
    assert d(metric="down", value=0.0, threshold=0, state="firing").transition == "resolved"


def test_targets_and_descriptions() -> None:
    assert SUPPORTED["site"] == ("errors_5xx", "cost", "vulnerabilities")
    assert "latency" not in SUPPORTED["local"]
    assert describe("down", 0, 3, "service") == "App is down (no healthy targets) for 3 min"
    assert (
        describe("errors_5xx", 2.5, 5, "site") == "Server errors above 2.5 % of requests for 5 min"
    )


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        ("http://hooks.example.com/x", "https://"),
        ("ftp://hooks.example.com/x", "https://"),
        ("https://user:pw@hooks.example.com/x", "user name"),
        ("https:///x", "no host"),
        ("https://hooks.example.com/x#frag", "fragment"),
        ("https://hooks.example.com/a b", "spaces"),
        ("https://hooks.example.com:99999/", "valid URL"),
    ],
)
def test_webhook_url_rules(url: str, fragment: str) -> None:
    with pytest.raises(ValueError, match=fragment):
        check_webhook_url(url, allow_private=False)


def test_public_addresses_only() -> None:
    for addr in ("127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                 "100.64.0.1", "::1", "fd00::1", "fe80::1", "::ffff:10.0.0.1", "224.0.0.1",
                 "0.0.0.0"):  # noqa: S104  # fmt: skip
        assert not delivery.public(addr), addr
    assert delivery.public("93.184.216.34")
    assert delivery.public("2606:4700::1111")


@pytest.fixture(scope="module")
def tls(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, Path]:
    return make_ca_and_cert(tmp_path_factory.mktemp("alerts-tls"))


def settings(tls: tuple[Path, Path, Path], **kw: object) -> Settings:
    ca = tls[0]
    values: dict[str, object] = {
        "trusted_hosts": ["test"], "log_format": "console", "webhook_ca_bundle": ca,
        "smtp_ca_bundle": ca, **kw,
    }  # fmt: skip
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


async def test_webhooks_to_private_addresses_are_refused(tls: tuple[Path, Path, Path]) -> None:
    async with WebhookServer(*tls[1:]) as hook:
        with pytest.raises(delivery.DeliveryError, match="private or reserved"):
            await delivery.send_webhook(
                settings(tls), url=hook.url, secret=b"s", payload={"text": "x"}
            )
        assert hook.hooks == []  # nothing was sent


async def test_signed_https_webhook_pinned_to_the_checked_address(
    tls: tuple[Path, Path, Path],
) -> None:
    s = settings(tls, webhook_allow_private_networks=True)
    async with WebhookServer(*tls[1:]) as hook:
        await delivery.send_webhook(s, url=hook.url, secret=b"k3y", payload={"text": "hello"})
        [got] = hook.hooks
        assert got.path == "/hooks/abc?token=secret-token"
        assert got.headers["host"] == f"localhost:{hook.port}"  # SNI and Host keep the name
        assert got.json() == {"text": "hello"}
        expected = hmac.new(
            b"k3y", got.headers["x-nimbora-timestamp"].encode() + b"." + got.body, hashlib.sha256
        ).hexdigest()
        assert got.headers["x-nimbora-signature"] == f"sha256={expected}"
        hook.status = 302
        with pytest.raises(delivery.DeliveryError, match="redirect"):
            await delivery.send_webhook(s, url=hook.url, secret=b"k", payload={})
        hook.status = 500
        with pytest.raises(delivery.DeliveryError, match="HTTP 500"):
            await delivery.send_webhook(s, url=hook.url, secret=b"k", payload={})
    untrusted = settings(tls, webhook_allow_private_networks=True, webhook_ca_bundle=None)
    async with WebhookServer(*tls[1:]) as hook:
        with pytest.raises(delivery.DeliveryError, match="could not be reached"):
            await delivery.send_webhook(untrusted, url=hook.url, secret=b"k", payload={})


async def test_email_uses_starttls_and_authenticates(tls: tuple[Path, Path, Path]) -> None:
    async with SmtpServer(*tls[1:]) as smtp:
        s = settings(
            tls, smtp_host="localhost", smtp_port=smtp.port, smtp_username="nimbora",
            smtp_password="smtp-pass", smtp_from="alerts@nimbora.test",
        )  # fmt: skip
        await delivery.send_email(
            s, to=["a@example.com", "b@example.com"], subject="Firing\r\nBcc: x@evil", text="hi"
        )
        [mail] = smtp.mails
        assert (mail.tls, mail.user) == (True, "nimbora")
        assert mail.recipients == ["a@example.com", "b@example.com"]
        assert mail.message["Subject"] == "Firing  Bcc: x@evil"  # no header injection
        assert mail.message["Bcc"] is None
        wrong = settings(
            tls, smtp_host="localhost", smtp_port=smtp.port, smtp_username="nimbora",
            smtp_password="wrong", smtp_from="alerts@nimbora.test",
        )  # fmt: skip
        with pytest.raises(delivery.DeliveryError, match="mail server"):
            await delivery.send_email(wrong, to=["a@example.com"], subject="x", text="y")
    with pytest.raises(delivery.DeliveryError, match="not configured"):
        await delivery.send_email(settings(tls), to=["a@example.com"], subject="x", text="y")


def test_production_refuses_unencrypted_smtp() -> None:
    with pytest.raises(ValueError, match="SMTP_SECURITY"):
        Settings(
            _env_file=None, environment="production", secret_key="x" * 40,
            trusted_hosts=["nimbora.example.com"], smtp_host="mail", smtp_security="none",
        )  # type: ignore[call-arg]  # fmt: skip
