from __future__ import annotations

import pytest
from pydantic import ValidationError

from nimbora.core.config import DEV_SECRET_KEY, Settings

STRONG_KEY = "k" * 48


def prod(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "production",
        "secret_key": STRONG_KEY,
        "trusted_hosts": ["nimbora.example.com"],
        "cors_origins": ["https://nimbora.example.com"],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_development_defaults_are_valid() -> None:
    settings = Settings(_env_file=None)
    assert settings.environment == "development"
    assert settings.openapi_enabled is True
    assert settings.effective_log_format == "console"


def test_comma_separated_lists_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIMBORA_TRUSTED_HOSTS", "a.example.com, *.b.example.com ,")
    monkeypatch.setenv("NIMBORA_CORS_ORIGINS", "https://a.example.com,http://localhost:3000")
    settings = Settings(_env_file=None)
    assert settings.trusted_hosts == ["a.example.com", "*.b.example.com"]
    assert settings.cors_origins == ["https://a.example.com", "http://localhost:3000"]


def test_valid_production_configuration() -> None:
    settings = prod()
    assert settings.is_production
    assert settings.openapi_enabled is False
    assert settings.effective_log_format == "json"


def test_production_rejects_every_insecure_setting_at_once() -> None:
    with pytest.raises(ValidationError) as excinfo:
        prod(secret_key=DEV_SECRET_KEY, debug=True, cors_origins=["*"], trusted_hosts=["*"])
    message = str(excinfo.value)
    for name in (
        "NIMBORA_SECRET_KEY",
        "NIMBORA_DEBUG",
        "NIMBORA_CORS_ORIGINS",
        "NIMBORA_TRUSTED_HOSTS",
    ):
        assert name in message
    assert DEV_SECRET_KEY not in message


def test_production_rejects_short_secret_key_without_echoing_it() -> None:
    short = "short-but-secret-value"
    with pytest.raises(ValidationError) as excinfo:
        prod(secret_key=short)
    assert short not in str(excinfo.value)


def test_validation_errors_never_echo_secret_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIMBORA_ENVIRONMENT", "production")
    monkeypatch.setenv("NIMBORA_SECRET_KEY", "tooshort-secret")
    monkeypatch.setenv("NIMBORA_DATABASE_URL", "postgresql+asyncpg://u:TOPSECRETPW@db/x")
    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)
    message = str(excinfo.value)
    assert "TOPSECRETPW" not in message
    assert "tooshort-secret" not in message


def test_production_rejects_empty_trusted_hosts() -> None:
    with pytest.raises(ValidationError, match="NIMBORA_TRUSTED_HOSTS"):
        prod(trusted_hosts=[])


def test_openapi_can_be_explicitly_enabled_in_production() -> None:
    assert prod(expose_openapi=True).openapi_enabled is True


def test_secrets_are_masked_in_repr() -> None:
    settings = Settings(
        _env_file=None,
        secret_key="super-secret-key-value-1234567890",
        database_url="postgresql+asyncpg://user:db-password@db:5432/nimbora",
        redis_url="redis://:redis-password@cache:6379/0",
    )
    text = repr(settings) + str(settings.model_dump())
    for secret in ("super-secret-key-value", "db-password", "redis-password"):
        assert secret not in text


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "postgresql://user:pw@db/nimbora"),
        ("database_url", "sqlite:///nimbora.db"),
        ("redis_url", "http://cache:6379"),
        ("cors_origins", ["example.com"]),
        ("cors_origins", ["https://example.com/"]),
    ],
)
def test_invalid_urls_are_rejected(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})  # type: ignore[arg-type]


def test_empty_optional_settings_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_APP_ID", "GITHUB_PRIVATE_KEY", "TEMPORAL_ADDRESS", "DATABASE_APP_ROLE"):
        monkeypatch.setenv(f"NIMBORA_{name}", "")
    settings = Settings(_env_file=None)
    assert settings.github_app_id is None
    assert settings.temporal_address is None
    assert settings.github_enabled is False


def test_production_requires_https_github_urls() -> None:
    with pytest.raises(ValidationError, match="NIMBORA_GITHUB_API_URL"):
        prod(github_api_url="http://127.0.0.1:9999")


def test_single_line_pem_keys_are_unescaped() -> None:
    settings = Settings(
        _env_file=None, github_private_key="-----BEGIN KEY-----\\nabc\\n-----END KEY-----"
    )
    assert settings.github_private_key is not None
    assert settings.github_private_key.get_secret_value().count("\n") == 2
