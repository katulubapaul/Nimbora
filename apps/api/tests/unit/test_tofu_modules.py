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
