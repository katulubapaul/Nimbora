"""Phase 5b: custom domains with HTTPS on ECS (real OpenTofu, ACM and ELB in moto).

moto issues DNS-validated certificates after a short wait instead of looking at DNS, so this
covers Nimbora's side (requests, records shown, polling, plans, retirement), not ACM's
validation itself. Not verified against real AWS.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import boto3
import pytest
from moto import settings as moto_settings

from tests.integration.test_ecs_deployments import ENV_URL, REGION, E, aws, pytestmark, run_on_aws

__all__ = ["pytestmark"]

DOMAINS = f"{ENV_URL}/domains"


@pytest.fixture(autouse=True)
def quick_acm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(moto_settings, "ACM_VALIDATION_WAIT", 1)


async def domains(e: E) -> dict[str, Any]:
    r = await e.api.get(DOMAINS, e.owner)
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


async def wait_for(e: E, hostname: str, status: str) -> dict[str, Any]:
    for _ in range(300):
        got = await domains(e)
        by_name = {d["hostname"]: d["status"] for d in got["domains"]}
        if by_name.get(hostname) == status:
            return got
        await asyncio.sleep(0.2)
    raise AssertionError(f"{hostname} never became {status}: {got}")


async def plan_domains(e: E, expected_kind: str) -> dict[str, Any]:
    r = await e.api.post(f"{DOMAINS}/plans", e.owner)
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["kind"] == expected_kind
    plan = await e.settle(body["plan"]["id"])
    assert plan["status"] == "awaiting_approval", plan
    ok = await e.api.post(
        f"/orgs/acme/infra/plans/{plan['id']}/approve", e.owner,
        json={"confirm": plan["stack_name"]},
    )  # fmt: skip
    assert ok.status_code == 200, ok.text
    try:
        done = await e.settle(plan["id"], ("applied", "failed"))
    finally:
        log = (await e.api.get(f"/orgs/acme/infra/plans/{plan['id']}/log", e.owner)).json()
        print("PLANLOG", log["content"][-4000:])
    assert done["status"] == "applied", log["content"][-3000:]
    return done


async def certificates(e: E) -> dict[str, list[str]]:
    acm = aws(e.moto, "acm")
    out = await asyncio.to_thread(acm.list_certificates)
    return {
        c["CertificateArn"]: c.get("SubjectAlternativeNameSummaries", [])
        for c in out["CertificateSummaryList"]
    }


async def https_listener(e: E) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    elb = aws(e.moto, "elbv2")
    [lb] = (await asyncio.to_thread(elb.describe_load_balancers))["LoadBalancers"]
    listeners = (
        await asyncio.to_thread(elb.describe_listeners, LoadBalancerArn=lb["LoadBalancerArn"])
    )["Listeners"]
    [https] = [x for x in listeners if x["Port"] == 443]
    rules = (await asyncio.to_thread(elb.describe_rules, ListenerArn=https["ListenerArn"]))["Rules"]
    certs = (
        await asyncio.to_thread(
            elb.describe_listener_certificates, ListenerArn=https["ListenerArn"]
        )
    )["Certificates"]
    return https, [r for r in rules if not r["IsDefault"]], [c["CertificateArn"] for c in certs]


async def test_custom_domains_on_ecs(e: E) -> None:
    await run_on_aws(e)
    got = await domains(e)
    assert (got["target"], got["supported"]) == ("aws", False)  # the 4e-1 role predates them
    assert "5b-1" in got["reason"]
    r = await e.api.post(DOMAINS, e.owner, json={"hostname": "app.example.com"})
    assert r.status_code == 409
    await e.db.execute("UPDATE cloud_connections SET template_version = '5b-1'")

    for bad in ("https://app.example.com", "*.example.com", "localhost", "10.0.0.1",
                "x.cloudfront.net", "a..b.com", "web.apps.localhost"):  # fmt: skip
        r = await e.api.post(DOMAINS, e.owner, json={"hostname": bad})
        assert r.status_code == 422, (bad, r.text)
    developer = await e.api.add_member(e.owner, "acme", "dev@example.com", "developer")
    assert (
        await e.api.post(DOMAINS, developer, json={"hostname": "a.example.com"})
    ).status_code == 403
    assert (await e.api.get(DOMAINS, developer)).status_code == 200

    # Add a name: Nimbora requests a certificate and shows what to put in DNS.
    r = await e.api.post(DOMAINS, e.owner, json={"hostname": "App.Example.com."})
    assert r.status_code == 201, r.text
    assert [d["hostname"] for d in r.json()["domains"]] == ["app.example.com"]
    dup = await e.api.post(DOMAINS, e.owner, json={"hostname": "app.example.com"})
    assert dup.status_code == 409
    got = await wait_for(e, "app.example.com", "ready")
    kinds = {(x["purpose"], x["type"]) for x in got["records"]}
    assert kinds == {("validation", "CNAME"), ("traffic", "CNAME")}
    [traffic] = [x for x in got["records"] if x["purpose"] == "traffic"]
    assert traffic["value"].endswith(".elb.amazonaws.com")
    assert got["plan_needed"] is True
    [first_arn] = list(await certificates(e))
    tags = (
        await asyncio.to_thread(
            aws(e.moto, "acm").list_tags_for_certificate, CertificateArn=first_arn
        )
    )["Tags"]
    assert {"Key": "managed-by", "Value": "nimbora"} in tags

    # First domain in this network: the load balancer gets its HTTPS listener, then the rule.
    await plan_domains(e, "network")
    https, rules, listener_certs = await https_listener(e)
    assert https["Protocol"] == "HTTPS"
    assert https["SslPolicy"] == "ELBSecurityPolicy-TLS13-1-2-2021-06"
    assert rules == []
    no_lb = await e.api.post(
        "/orgs/acme/infra/network-plans", e.owner,
        json={"connection_id": e.connection_id, "region": REGION, "load_balancer": False},
    )  # fmt: skip
    assert no_lb.status_code == 409  # custom domains rely on the load balancer's HTTPS listener
    await plan_domains(e, "service")
    got = await wait_for(e, "app.example.com", "live")
    assert got["domains"][0]["https_url"] == "https://app.example.com/"
    assert got["plan_needed"] is False
    _, rules, listener_certs = await https_listener(e)
    [rule] = rules
    [host] = [c for c in rule["Conditions"] if c["Field"] == "host-header"]
    assert host["HostHeaderConfig"]["Values"] == ["app.example.com"]
    assert rule["Actions"][0]["Type"] == "forward"
    assert first_arn in listener_certs

    # A second name needs a new certificate covering both; the old one is deleted after the swap.
    await e.api.post(DOMAINS, e.owner, json={"hostname": "www.example.com"})
    got = await wait_for(e, "www.example.com", "ready")
    assert {d["hostname"]: d["status"] for d in got["domains"]}["app.example.com"] == "live"
    await plan_domains(e, "service")
    await wait_for(e, "www.example.com", "live")
    for _ in range(100):
        if first_arn not in await certificates(e):
            break
        await asyncio.sleep(0.2)
    remaining = await certificates(e)
    assert first_arn not in remaining  # the replaced certificate was deleted from ACM
    assert len(remaining) == 2  # the two-name certificate and the listener's placeholder
    _, rules, _ = await https_listener(e)
    assert sorted(rules[0]["Conditions"][0]["HostHeaderConfig"]["Values"]) == [
        "app.example.com", "www.example.com",
    ]  # fmt: skip

    # Removing a name keeps it attached until a plan detaches it; the certificate stays.
    r = await e.api.delete(f"{DOMAINS}/app.example.com", e.owner)
    assert r.status_code == 200, r.text
    assert {d["hostname"]: d["status"] for d in r.json()["domains"]} == {
        "www.example.com": "live", "app.example.com": "removing",
    }  # fmt: skip
    assert r.json()["plan_needed"] is True
    await plan_domains(e, "service")
    got = await domains(e)
    assert [(d["hostname"], d["status"]) for d in got["domains"]] == [("www.example.com", "live")]
    _, rules, _ = await https_listener(e)
    assert rules[0]["Conditions"][0]["HostHeaderConfig"]["Values"] == ["www.example.com"]

    # Removing the last one detaches everything and deletes the certificate.
    await e.api.delete(f"{DOMAINS}/www.example.com", e.owner)
    await plan_domains(e, "service")
    _, rules, listener_certs = await https_listener(e)
    assert rules == []
    # The worker deletes the certificate in ACM, then marks its row: wait for both.
    for _ in range(100):
        rows = await e.db.fetch("SELECT status FROM certificates")
        if len(await certificates(e)) == 1 and {r["status"] for r in rows} == {"deleted"}:
            break
        await asyncio.sleep(0.2)
    assert len(await certificates(e)) == 1  # only the placeholder is left
    statuses = await e.db.fetch("SELECT status FROM certificates")
    assert {s["status"] for s in statuses} == {"deleted"}
    actions = {r["action"] for r in await e.db.fetch("SELECT action FROM audit_events")}
    assert {"domain.add", "domain.remove", "certificate.issued"} <= actions


async def test_failed_certificates_can_be_retried(e: E) -> None:
    await run_on_aws(e)
    await e.db.execute("UPDATE cloud_connections SET template_version = '5b-1'")
    r = await e.api.post(DOMAINS, e.owner, json={"hostname": "shop.example.com"})
    assert r.status_code == 201, r.text
    await wait_for(e, "shop.example.com", "ready")
    # Pretend ACM refused it (moto always issues): the UI shows the reason and offers a retry.
    await e.db.execute("UPDATE certificates SET status = 'failed', error = 'CAA says no'")
    got = await domains(e)
    assert got["domains"][0]["status"] == "failed"
    assert got["certificate"]["error"] == "CAA says no"
    plan = await e.api.post(f"{DOMAINS}/plans", e.owner)
    assert plan.status_code == 409
    r = await e.api.post(f"{DOMAINS}/certificate-retries", e.owner)
    assert r.status_code == 200, r.text
    await wait_for(e, "shop.example.com", "ready")
    rows = await e.db.fetch("SELECT status FROM certificates ORDER BY created_at")
    assert [x["status"] for x in rows][-1] == "issued"
    # An environment with certificates cannot be deleted until its domains are removed.
    assert (await e.api.delete(ENV_URL, e.owner)).status_code == 409


async def test_custom_domain_on_a_static_site(e: E) -> None:
    await e.db.execute("UPDATE cloud_connections SET template_version = '5b-1'")
    await e.run_plan(
        "/orgs/acme/infra/site-plans",
        {"connection_id": e.connection_id, "project": "web", "environment": "production"},
    )
    got = await domains(e)
    assert (got["target"], got["supported"]) == ("site", True)
    r = await e.api.post(DOMAINS, e.owner, json={"hostname": "docs.example.org"})
    assert r.status_code == 201, r.text
    got = await wait_for(e, "docs.example.org", "ready")
    [traffic] = [x for x in got["records"] if x["purpose"] == "traffic"]
    assert traffic["value"].endswith(".cloudfront.net")
    # CloudFront only takes certificates from us-east-1, whatever the site's region.
    listed = await asyncio.to_thread(_acm_us_east_1(e).list_certificates)
    [arn] = [c["CertificateArn"] for c in listed["CertificateSummaryList"]]
    assert ":us-east-1:" in arn
    await plan_domains(e, "site")  # no network step for CloudFront
    got = await wait_for(e, "docs.example.org", "live")
    site = await e.db.fetchrow("SELECT outputs FROM infra_stacks WHERE kind = 'site'")
    assert site is not None
    outputs = site["outputs"] if isinstance(site["outputs"], dict) else json.loads(site["outputs"])
    config = (
        await asyncio.to_thread(
            aws(e.moto, "cloudfront").get_distribution_config, Id=outputs["distribution_id"]
        )
    )["DistributionConfig"]
    assert config["Aliases"]["Items"] == ["docs.example.org"]
    assert config["ViewerCertificate"]["ACMCertificateArn"] == arn
    assert config["ViewerCertificate"]["SSLSupportMethod"] == "sni-only"
    assert config["ViewerCertificate"]["MinimumProtocolVersion"] == "TLSv1.2_2021"


def _acm_us_east_1(e: E) -> Any:
    return boto3.client(
        "acm", endpoint_url=e.moto, region_name="us-east-1", aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )  # fmt: skip
