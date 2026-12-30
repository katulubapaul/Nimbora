"""Static checks of the OpenTofu modules for rules the emulators cannot evaluate."""

from __future__ import annotations

from nimbora.modules.infra import tofu


def module_text(kind: str) -> str:
    return "\n".join(p.read_text() for p in sorted(tofu.MODULE_DIRS[kind].glob("*.tf")))


def test_site_bucket_requires_tls_and_admits_only_its_distribution() -> None:
    text = module_text("site")
    assert '"aws:SecureTransport" = "false"' in text  # moto ignores conditions; AWS does not
    assert 'Principal = { Service = "cloudfront.amazonaws.com" }' in text
    assert '"AWS:SourceArn" = aws_cloudfront_distribution.site.arn' in text
    assert "restrict_public_buckets = true" in text
    assert 'viewer_protocol_policy = "redirect-to-https"' in text


def test_database_is_private_and_keeps_a_final_snapshot() -> None:
    text = module_text("postgres")
    assert "publicly_accessible    = false" in text
    assert "storage_encrypted     = true" in text
    assert "skip_final_snapshot       = false" in text
    assert "manage_master_user_password   = true" in text


def test_emulator_overrides_touch_only_known_fields() -> None:
    assert set(tofu._EMULATOR_IGNORES) == {"site"}
    assert set(tofu._EMULATOR_IGNORES["site"]) == {
        "aws_s3_bucket_policy", "aws_cloudfront_distribution",
    }  # fmt: skip


def _block(text: str, header: str) -> str:
    """The body of one top-level HCL block (modules are tofu-fmt formatted)."""
    start = text.index(header)
    end = text.find("\n}\n", start)
    return text[start : end + 2]


def test_https_listener_uses_a_modern_tls_policy_and_redirects_http() -> None:
    text = module_text("network")
    https = _block(text, 'resource "aws_lb_listener" "https"')
    assert '"ELBSecurityPolicy-TLS13-1-2-2021-06"' in https
    assert 'status_code  = "404"' in https  # names Nimbora does not host get nothing
    redirect = _block(text, 'resource "aws_lb_listener" "http_redirect"')
    assert 'protocol    = "HTTPS"' in redirect
    assert '"HTTP_301"' in redirect
    # Nothing HTTPS-related exists unless the network asks for it.
    for header in (
        'resource "tls_private_key" "placeholder"',
        'resource "tls_self_signed_cert" "placeholder"',
        'resource "aws_acm_certificate" "placeholder"',
        'resource "aws_lb_listener" "https"',
        'resource "aws_lb_listener" "http_redirect"',
    ):
        assert "= local.https ? 1 : 0" in _block(text, header), header


def test_domains_attach_only_with_a_certificate() -> None:
    site = module_text("site")
    assert 'ssl_support_method             = var.certificate_arn == "" ? null : "sni-only"' in site
    assert 'minimum_protocol_version       = "TLSv1.2_2021"' in site
    assert "acm:us-east-1:" in site  # CloudFront only accepts us-east-1 certificates
    service = module_text("service")
    rule = _block(service, 'resource "aws_lb_listener_rule" "domains"')
    assert "host_header" in rule
    assert "count        = local.domains ? 1 : 0" in rule
    assert "length(var.hostnames) <= 5" in service
