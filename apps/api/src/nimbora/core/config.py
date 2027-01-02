"""Application settings loaded from ``NIMBORA_*`` environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from nimbora.core.crypto import CryptoError, parse_key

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
    # Opening a connection; separate from the (short) readiness probe timeout so a busy
    # database or host does not turn ordinary requests into errors.
    database_connect_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # Role the API connects as (non-superuser, no BYPASSRLS). When set while running migrations,
    # the migration grants this role the minimum privileges it needs.
    database_app_role: str | None = Field(default=None, pattern=r"^[a-z_][a-z0-9_]{0,62}$")

    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    redis_socket_timeout_seconds: float = Field(default=2.0, gt=0)

    cors_origins: CommaList = Field(default_factory=list)
    trusted_hosts: CommaList = Field(default_factory=lambda: ["localhost", "127.0.0.1"])
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024)
    readiness_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    # Temporal (workflows). Unset disables features that need it; they answer 503 with a reason.
    temporal_address: str | None = None
    temporal_namespace: str = "default"
    temporal_task_queue: str = "nimbora"

    # Filesystem artifact store shared by the API and the worker (source snapshots).
    artifacts_dir: Path = Path("var/artifacts")
    upload_max_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)
    snapshot_max_bytes: int = Field(default=100 * 1024 * 1024, ge=1024)
    webhook_max_bytes: int = Field(default=25 * 1024 * 1024, ge=1024)

    # Builds (BuildKit). Unset buildkit_addr disables builds (endpoints answer 503).
    buildkit_addr: str | None = Field(default=None, pattern=r"^(tcp|unix)://[A-Za-z0-9._:/-]+$")
    buildctl_path: str = "buildctl"
    registry: str = Field(default="registry:5000", pattern=r"^[A-Za-z0-9.-]+(:[0-9]{1,5})?$")
    registry_prefix: str = Field(default="nimbora", pattern=r"^[a-z0-9]+([._-][a-z0-9]+)*$")
    registry_insecure: bool = False  # plain HTTP registry (the bundled one on a private network)
    registry_username: str | None = None
    registry_password: SecretStr | None = None
    build_timeout_seconds: int = Field(default=1800, ge=60, le=6 * 3600)
    build_log_max_bytes: int = Field(default=5 * 1024 * 1024, ge=64 * 1024)
    build_context_max_bytes: int = Field(default=500 * 1024 * 1024, ge=1024 * 1024)
    builds_per_org_limit: int = Field(default=2, ge=1, le=50)
    # Where build contexts are extracted (defaults to the system temp dir).
    build_work_dir: Path | None = None

    # Deployments (local Docker target via the deploy agent).
    deploy_agent_url: str | None = Field(
        default=None, pattern=r"^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$"
    )
    deploy_agent_token: SecretStr | None = None
    apps_domain: str = Field(
        default="apps.localhost", pattern=r"^[a-z0-9]([a-z0-9.-]{0,200}[a-z0-9])?$"
    )
    apps_url_scheme: Literal["http", "https"] = "http"
    apps_url_port: int | None = Field(default=8080, ge=1, le=65535)

    # Deploy agent (only the agent process uses these).
    # The agent joins every org's app network (to health-check apps), so it must not listen on
    # all interfaces: bind it to its address on the private network it shares with the worker.
    agent_listen_host: str = "127.0.0.1"
    agent_docker_socket: str = "/var/run/docker.sock"
    agent_docker_api: str = "v1.43"
    agent_pull_registry: str | None = Field(default=None, pattern=r"^[A-Za-z0-9.-]+(:[0-9]{1,5})?$")
    agent_caddy_admin_url: str = "http://caddy:2019"
    agent_caddy_server: str = "apps"
    agent_container_name: str = "nimbora-agent"
    agent_caddy_container_name: str = "nimbora-caddy"
    agent_dial_by: Literal["name", "ip"] = "name"  # "ip" only for tests without Docker DNS
    agent_health_timeout_seconds: int = Field(default=90, ge=5, le=900)
    app_memory_mb: int = Field(default=512, ge=64, le=65536)
    app_cpus: float = Field(default=1.0, gt=0, le=64)
    app_pids_limit: int = Field(default=512, ge=16, le=65536)

    # GitHub App. All of app_id, app_slug, client_id, client_secret, private_key, webhook_secret
    # must be set for GitHub features to be enabled.
    github_app_id: int | None = None
    github_app_slug: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,99}$")
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    github_private_key: SecretStr | None = None
    github_webhook_secret: SecretStr | None = None
    github_api_url: str = "https://api.github.com"
    github_web_url: str = "https://github.com"
    # Where browsers reach the web app (no trailing slash). Needed for "Sign in with GitHub":
    # GitHub redirects to <public_web_url>/auth/github/callback, which must be registered as a
    # callback URL on the App. Unset: GitHub sign-in is off.
    public_web_url: str | None = None

    # AWS (Phase 4). Nimbora's own identity: the IAM role or user the worker runs as (from the
    # standard AWS credential chain). Customer roles trust exactly this principal. Unset: AWS off.
    aws_principal_arn: str | None = Field(
        default=None, pattern=r"^arn:aws:iam::[0-9]{12}:(role|user)/[A-Za-z0-9+=,.@_/-]{1,512}$"
    )
    aws_sts_region: str = Field(default="us-east-1", pattern=r"^[a-z]{2}(-gov)?-[a-z]+-[0-9]$")
    # Override every AWS endpoint (STS, S3, EC2, ...): emulators in tests, private endpoints.
    aws_endpoint_url: str | None = None
    # CA bundle for AWS endpoints with a private certificate authority (VPC or emulator
    # endpoints). Used by boto3 and OpenTofu. Unset: the system trust store.
    aws_ca_bundle: Path | None = None

    # OpenTofu runner (Phase 4b, worker only). Providers install only from the local mirror.
    tofu_path: str = "tofu"
    tofu_mirror_dir: Path = Path("/opt/nimbora/tofu-mirror")
    tofu_plugin_cache_dir: Path = Path("var/tofu-plugin-cache")
    infra_work_dir: Path = Path("var/infra-work")
    infra_timeout_seconds: int = Field(default=1800, ge=60, le=7200)
    infra_log_max_bytes: int = Field(default=1024 * 1024, ge=16 * 1024, le=32 * 1024 * 1024)
    # Drift checks (Phase 4e): how often the worker compares each stack with AWS. 0 disables.
    drift_check_interval_hours: int = Field(default=24, ge=0, le=24 * 7)
    # Apps on ECS (Phase 4c, worker only).
    ecs_rollout_timeout_seconds: int = Field(default=1200, ge=60, le=3600)
    ecs_poll_seconds: float = Field(default=10.0, ge=0.1, le=60)
    # AI assistant (Phase 6). "none": off. Only the worker calls the provider.
    ai_provider: Literal["none", "bedrock", "openai"] = "none"
    ai_bedrock_model_id: str | None = None
    ai_bedrock_region: str = "us-east-1"
    ai_openai_base_url: str | None = None  # any OpenAI-compatible endpoint, e.g. a local model
    ai_openai_api_key: SecretStr | None = None
    ai_openai_model: str | None = None
    ai_timeout_seconds: float = Field(default=60, ge=5, le=300)
    ai_explanations_per_hour: int = Field(default=20, ge=1, le=1000)
    ai_assistant_turns_per_hour: int = Field(default=30, ge=1, le=1000)
    # Phase 6d: organizations may bring their own OpenAI-compatible endpoint (off by default:
    # the worker then calls URLs that admins choose). Private addresses (and plain http) only
    # if this instance allows them, e.g. for models on the same network.
    ai_org_endpoints_enabled: bool = False
    ai_org_endpoints_allow_private_networks: bool = False
    ai_org_endpoints_ca_bundle: Path | None = None  # extra CA for those endpoints (tests)
    # Costs (Phase 5f): Cost Explorer reads per connection (0 turns the schedule off).
    cost_refresh_interval_hours: int = Field(default=24, ge=0, le=24 * 7)
    # Image scanning (Phase 5e). Unset path: scanning is off. The database lives in the cache.
    trivy_path: str | None = None
    trivy_cache_dir: Path = Path("var/trivy")
    trivy_timeout_seconds: int = Field(default=600, ge=60, le=3600)
    trivy_skip_db_update: bool = False  # offline installs that update the database themselves
    trivy_db_repository: str | None = None  # a mirror of ghcr.io/aquasecurity/trivy-db
    image_rescan_interval_hours: int = Field(default=24, ge=0, le=24 * 7)
    # Alerts (Phase 5d). The worker checks every enabled rule this often (0 turns checks off).
    alert_check_interval_minutes: int = Field(default=1, ge=0, le=60)
    # Email notifications go through the operator's SMTP server. Unset host: email is off.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    smtp_ca_bundle: Path | None = None  # extra CA for the SMTP server (tests, private CAs)
    smtp_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # Webhooks may only reach public HTTPS addresses unless this is on (self-hosted receivers).
    webhook_allow_private_networks: bool = False
    webhook_ca_bundle: Path | None = None  # extra CA for webhook receivers (private CAs, tests)
    # Logs and metrics (Phase 5c): how much one log read may return, and reads per user.
    logs_max_bytes: int = Field(default=256 * 1024, ge=16 * 1024, le=1024 * 1024)
    observability_reads_per_minute: int = Field(default=30, ge=1, le=600)
    # Custom domains (Phase 5b): how often the worker asks ACM whether a certificate is issued.
    certificate_poll_seconds: int = Field(default=60, ge=1, le=3600)
    image_copy_max_bytes: int = Field(default=10 * 1024**3, ge=1024**2)  # per image

    # Key-encryption key for secrets stored in Nimbora (Phase 5a): 32 random bytes, base64.
    # Unset: secret variables cannot be stored. Generate: python -c "import base64,os;
    # print(base64.b64encode(os.urandom(32)).decode())"
    secrets_key: SecretStr | None = None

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

    @field_validator(
        "temporal_address",
        "github_app_id",
        "github_app_slug",
        "github_client_id",
        "github_client_secret",
        "github_private_key",
        "github_webhook_secret",
        "database_app_role",
        "buildkit_addr",
        "registry_username",
        "registry_password",
        "deploy_agent_url",
        "deploy_agent_token",
        "agent_pull_registry",
        "public_web_url",
        "aws_principal_arn",
        "aws_endpoint_url",
        "aws_ca_bundle",
        "secrets_key",
        "smtp_host",
        "smtp_username",
        "smtp_password",
        "smtp_from",
        "smtp_ca_bundle",
        "webhook_ca_bundle",
        "trivy_path",
        "trivy_db_repository",
        "ai_bedrock_model_id",
        "ai_openai_base_url",
        "ai_openai_api_key",
        "ai_openai_model",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        # Docker Compose passes unset variables as empty strings ("${VAR:-}").
        return None if value == "" else value

    @field_validator("github_private_key", mode="before")
    @classmethod
    def _unescape_private_key(cls, value: object) -> object:
        # Allow PEM keys passed in one-line env vars with literal "\n" sequences.
        if isinstance(value, str) and "\\n" in value:
            return value.replace("\\n", "\n")
        return value

    @field_validator("github_api_url", "github_web_url")
    @classmethod
    def _validate_github_urls(cls, value: str) -> str:
        if not value.startswith("https://") and not value.startswith("http://127.0.0.1"):
            raise ValueError("GitHub URLs must use https://")
        return value.rstrip("/")

    @field_validator("secrets_key")
    @classmethod
    def _validate_secrets_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            try:
                parse_key(value.get_secret_value())
            except CryptoError as exc:
                raise ValueError(f"NIMBORA_SECRETS_KEY is not usable: {exc}") from None
        return value

    @field_validator("public_web_url")
    @classmethod
    def _validate_public_web_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith(("http://", "https://")) or any(c in value for c in "?#"):
            raise ValueError("public_web_url must be an http(s) origin, optionally with a path")
        return value.rstrip("/")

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
        for name in ("github_api_url", "github_web_url"):
            if not getattr(self, name).startswith("https://"):
                problems.append(f"NIMBORA_{name.upper()} must use https://")
        if self.aws_endpoint_url and not self.aws_endpoint_url.startswith("https://"):
            problems.append("NIMBORA_AWS_ENDPOINT_URL must use https://")
        if self.public_web_url and not self.public_web_url.startswith("https://"):
            problems.append("NIMBORA_PUBLIC_WEB_URL must use https://")
        if self.ai_openai_base_url and not self.ai_openai_base_url.startswith("https://"):
            problems.append("NIMBORA_AI_OPENAI_BASE_URL must use https://")
        if self.smtp_host and self.smtp_security == "none":
            problems.append("NIMBORA_SMTP_SECURITY must be starttls or tls")
        if problems:
            raise ValueError("Insecure production configuration: " + "; ".join(problems))
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def ai_configured(self) -> str | None:
        """Why AI is not usable on this instance, or None if it is."""
        if self.ai_provider == "none":
            return "The instance operator has not configured an AI provider (NIMBORA_AI_PROVIDER)."
        if self.ai_provider == "bedrock" and not self.ai_bedrock_model_id:
            return "NIMBORA_AI_BEDROCK_MODEL_ID is not set."
        if self.ai_provider == "openai" and not (self.ai_openai_base_url and self.ai_openai_model):
            return "NIMBORA_AI_OPENAI_BASE_URL and NIMBORA_AI_OPENAI_MODEL must be set."
        return None

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @property
    def github_enabled(self) -> bool:
        return all(
            (
                self.github_app_id,
                self.github_app_slug,
                self.github_client_id,
                self.github_client_secret,
                self.github_private_key,
                self.github_webhook_secret,
            )
        )

    @property
    def aws_enabled(self) -> bool:
        return self.aws_principal_arn is not None

    @property
    def github_signin_enabled(self) -> bool:
        return self.github_enabled and self.public_web_url is not None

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
