from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from nimbora.modules.infra.schemas import PlanOut

DomainStatus = Literal[
    "live",  # attached and serving HTTPS
    "requesting",  # the certificate request has not reached ACM yet
    "validating",  # waiting for the DNS validation records
    "ready",  # certificate issued: plan to attach
    "failed",  # ACM could not issue the certificate (see certificate.error)
    "removing",  # removed here, still attached until a domain plan applies
]


class DomainIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hostname: str = Field(min_length=1, max_length=300)


class DomainOut(BaseModel):
    hostname: str
    status: DomainStatus
    https_url: str | None  # set once live


class DnsRecord(BaseModel):
    purpose: Literal["validation", "traffic"]
    hostname: str
    type: str
    name: str
    value: str


class CertificateOut(BaseModel):
    status: str
    hostnames: list[str]
    error: str | None


class DomainsOut(BaseModel):
    target: Literal["aws", "site", "local"]
    supported: bool
    reason: str | None  # why domains cannot be added here, if not supported
    dns_target: str | None  # what traffic records point at
    domains: list[DomainOut]
    records: list[DnsRecord]
    certificate: CertificateOut | None  # the newest certificate for these names
    plan_needed: bool  # attached names differ from the list and a plan can fix that
    max_domains: int


class DomainPlanOut(BaseModel):
    kind: Literal["network", "service", "site"]  # network: HTTPS listener first, then again
    plan: PlanOut
