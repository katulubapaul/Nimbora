"""Application settings loaded from ``NIMBORA_*`` environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEV_SECRET_KEY = "insecure-development-key-do-not-use-in-production"  # noqa: S105
MIN_SECRET_KEY_LENGTH = 32

Environment = Literal["development", "test", "production"]
LogFormat = Literal["json", "console"]
CommaList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    """Runtime configuration. Secret-bearing values use ``SecretStr`` so they never print."""

    model_config = SettingsConfigDict(
        env_prefix="NIMBORA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        # Validation errors must never echo raw input: it contains secrets and DSN passwords.
        hide_input_in_errors=True,
    )

    environment: Environment = "development"
    debug: bool = False

    secret_key: SecretStr = SecretStr(DEV_SECRET_KEY)

    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://nimbora:nimbora@localhost:5432/nimbora"
    )
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    database_statement_timeout_ms: int = Field(default=30_000, ge=100)

    # Role the API connects as (non-superuser, no BYPASSRLS). When set while running migrations,
    # the migration grants this role the minimum privileges it needs.
    database_app_role: str | None = Field(default=None, pattern=r"^[a-z_][a-z0-9_]{0,62}$")

    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    redis_socket_timeout_seconds: float = Field(default=2.0, gt=0)

    cors_origins: CommaList = Field(default_factory=list)
    trusted_hosts: CommaList = Field(default_factory=lambda: ["localhost", "127.0.0.1"])
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024)
    readiness_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    signup_enabled: bool = True
    session_idle_days: int = Field(default=7, ge=1, le=90)
    session_absolute_days: int = Field(default=30, ge=1, le=365)

    expose_openapi: bool | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: LogFormat | None = None

    @field_validator("cors_origins", "trusted_hosts", mode="before")
    @classmethod
    def _split_comma_list(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("cors_origins")
    @classmethod
    def _validate_origins(cls, value: list[str]) -> list[str]:
        for origin in value:
            if origin != "*" and not origin.startswith(("http://", "https://")):
                raise ValueError(f"CORS origin must start with http:// or https://: {origin!r}")
            if origin.endswith("/"):
                raise ValueError(f"CORS origin must not end with '/': {origin!r}")
        return value

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("database_url must use the postgresql+asyncpg:// scheme")
        return value

    @field_validator("redis_url")
    @classmethod
    def _validate_redis_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(("redis://", "rediss://", "unix://")):
            raise ValueError("redis_url must use redis://, rediss://, or unix://")
        return value

    @model_validator(mode="after")
    def _enforce_production_safety(self) -> Self:
        if self.environment != "production":
            return self
        problems: list[str] = []
        key = self.secret_key.get_secret_value()
        if key == DEV_SECRET_KEY or len(key) < MIN_SECRET_KEY_LENGTH:
            problems.append(
                f"NIMBORA_SECRET_KEY must be set to a random value of at least "
                f"{MIN_SECRET_KEY_LENGTH} characters"
            )
        if self.debug:
            problems.append("NIMBORA_DEBUG must be false")
        if "*" in self.cors_origins:
            problems.append("NIMBORA_CORS_ORIGINS must not contain '*'")
        if "*" in self.trusted_hosts or not self.trusted_hosts:
            problems.append("NIMBORA_TRUSTED_HOSTS must list explicit host names")
        if problems:
            raise ValueError("Insecure production configuration: " + "; ".join(problems))
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def openapi_enabled(self) -> bool:
        if self.expose_openapi is not None:
            return self.expose_openapi
        return not self.is_production

    @property
    def effective_log_format(self) -> LogFormat:
        if self.log_format is not None:
            return self.log_format
        return "json" if self.is_production else "console"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
