"""Which host names can be custom domains."""

from __future__ import annotations

import pytest

from nimbora.modules.domains.names import InvalidDomainNameError, normalize


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("www.example.com", "www.example.com"),
        ("  App.Example.COM. ", "app.example.com"),
        ("xn--bcher-kva.example.org", "xn--bcher-kva.example.org"),
        ("a-b.c-d.co.uk", "a-b.c-d.co.uk"),
        ("example.com", "example.com"),
    ],
)
def test_accepts_and_normalizes(raw: str, expected: str) -> None:
    assert normalize(raw, apps_domain="apps.localhost") == expected


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        ("", "Enter a domain"),
        ("https://www.example.com", "only the host name"),
        ("www.example.com/path", "only the host name"),
        ("www.example.com:8443", "only the host name"),
        ("user@example.com", "only the host name"),
        ("*.example.com", "Wildcard"),
        ("bücher.example", "punycode"),
        ("a" * 64 + ".com", "letters, digits"),
        ("-bad.example.com", "letters, digits"),
        ("bad-.example.com", "letters, digits"),
        ("a..example.com", "letters, digits"),
        ("under_score.example.com", "letters, digits"),
        ("localhost", "at least one dot"),
        ("10.0.0.1", "IP addresses"),
        ("x." * 126 + "com", "253"),
        ("web.prod.acme.apps.example.net", "apps domain"),
        ("apps.example.net", "apps domain"),
        ("abc.cloudfront.net", "reserved"),
        ("my-lb-1.eu-west-1.elb.amazonaws.com", "reserved"),
        ("app.localhost", "reserved"),
        ("app.internal", "reserved"),
    ],
)
def test_rejects(raw: str, fragment: str) -> None:
    with pytest.raises(InvalidDomainNameError, match=fragment):
        normalize(raw, apps_domain="apps.example.net")
