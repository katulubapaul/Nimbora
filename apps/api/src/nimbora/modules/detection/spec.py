"""The application spec produced by detection and confirmed by users. Builds (3b) consume it."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from nimbora.core.paths import relative_path

Runtime = Literal["docker", "node", "python", "go", "static"]
Service = Literal["postgres", "redis", "mysql", "mongodb"]
Confidence = Literal["high", "medium", "low"]

# Commands come from untrusted repositories. They are shown to users and, in Phase 3b, run only
# inside isolated build containers. Control characters (including newlines) are not allowed.
Command = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]
RelPath = Annotated[str, AfterValidator(relative_path)]
EnvName = Annotated[str, StringConstraints(pattern=r"^[A-Z_][A-Z0-9_]{0,127}$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)]


class Evidence(BaseModel):
    file: str
    reason: str


class AppSpecFields(BaseModel):
    """Fields a user may edit and confirm."""

    model_config = ConfigDict(extra="forbid")

    runtime: Runtime | None = None
    framework: Short | None = None
    runtime_version: Short | None = None
    package_manager: Short | None = None
    install_command: Command | None = None
    build_command: Command | None = None
    start_command: Command | None = None
    output_directory: RelPath | None = None
    port: Annotated[int, Field(ge=1, le=65535)] | None = None
    dockerfile: RelPath | None = None
    services: Annotated[list[Service], Field(max_length=10)] = Field(default_factory=list)
    env_vars: Annotated[list[EnvName], Field(max_length=200)] = Field(default_factory=list)


class AppSpec(AppSpecFields):
    """Detection result: editable fields plus how sure we are and why."""

    model_config = ConfigDict(extra="forbid")

    root_directory: str = ""
    confidence: Confidence = "low"
    evidence: list[Evidence] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
