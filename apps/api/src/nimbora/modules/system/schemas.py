from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

CheckStatus = Literal["ok", "error"]


class LivenessResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ok"] = "ok"


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: CheckStatus
    latency_ms: float


class ReadinessResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "degraded"]
    checks: dict[str, CheckResult]


class SystemInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: Literal["nimbora"] = "nimbora"
    version: str
    api_version: Literal["v1"] = "v1"
