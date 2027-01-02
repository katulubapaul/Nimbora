"""Phase 6c: alert-rule and app-size proposals, app sizes, and the organization's auto-approval
policy (fake model with scripted tool calls)."""

from __future__ import annotations

import uuid

from tests.integration.test_assistant_chat import CHAT, ENV, A, a, pytestmark

__all__ = ["a", "pytestmark"]


async def test_auto_approval_policy_is_limited_and_audited(a: A) -> None:
    dev = await a.api.add_member(a.owner, "acme", "dev@example.com", "developer")
    # Only admins set it, and only low-risk kinds.
    r = await a.api.patch("/orgs/acme", dev, json={"ai_auto_approve": ["set_variable"]})
    assert r.status_code == 403
    for bad in (["database_size"], ["app_size"], ["anything"]):
        r = await a.api.patch("/orgs/acme", a.owner, json={"ai_auto_approve": bad})
        assert r.status_code == 422, bad
    r = await a.api.patch(
        "/orgs/acme",
        a.owner,
        json={"ai_auto_approve": ["set_variable", "rollback", "set_variable"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ai_auto_approve"] == ["rollback", "set_variable"]
    meta = await a.db.fetchval(
        "SELECT metadata FROM audit_events WHERE action = 'org.update' ORDER BY created_at DESC"
    )
    assert "rollback" in str(meta)

    # A developer's plain-variable proposal applies at once, as the agent acting for them.
    await a.release(1)
    await a.release(2, live=True)
    a.llm.script = [
        [("propose_set_variable", {"name": "LOG_LEVEL", "value": "warn", "reason": "noise"}),
         ("propose_delete_variable", {"name": "API_KEY", "reason": "unused"}),
         ("propose_rollback", {"version": 1, "reason": "v2 is broken"})],
        "Done.",
    ]  # fmt: skip
    conv = await a.start("Tidy up", dev)
    [turn] = conv["turns"]
    summaries = [c["summary"] for c in turn["tool_calls"]]
    assert summaries[0] == "proposed set variable; auto-approved and applied"
    assert summaries[1] == "proposed delete variable"  # not in the policy: waits for a person
    assert summaries[2] == "proposed rollback; auto-approval failed"  # no deploy agent here
    results = [m["content"] for m in a.llm.requests[1]["messages"] if m["role"] == "tool"]
    assert "approved this automatically" in results[0]
    assert "failed its checks" in results[2]
    props = {p["kind"]: p for p in conv["proposals"]}
    assert (props["set_variable"]["status"], props["set_variable"]["auto_approved"]) == (
        "approved", True,
    )  # fmt: skip
    assert props["set_variable"]["decided_by_user_id"] is None
    assert (props["rollback"]["status"], props["rollback"]["auto_approved"]) == ("open", False)
    assert props["rollback"]["error"]
    assert props["delete_variable"]["status"] == "open"
    plain = (await a.api.get(f"{ENV}/variables", a.owner)).json()["variables"]
    assert {v["name"]: v["value"] for v in plain}["LOG_LEVEL"] == "warn"
    dev_id = uuid.UUID((await a.api.me(dev))["id"])
    rows = await a.db.fetch(
        "SELECT action, actor_type, on_behalf_of_user_id FROM audit_events "
        "WHERE action IN ('ai.proposal.auto_approve', 'variable.set') "
        "AND actor_type = 'agent' ORDER BY created_at"
    )
    assert [(r["action"], r["on_behalf_of_user_id"]) for r in rows] == [
        ("ai.proposal.auto_approve", dev_id), ("variable.set", dev_id),
        ("ai.proposal.auto_approve", dev_id),  # the rollback attempt
    ]  # fmt: skip
    again = await a.api.post(f"{CHAT}/proposals/{props['set_variable']['id']}/approve", a.owner)
    assert again.status_code == 409

    # Never in protected environments.
    r = await a.api.patch(ENV, a.owner, json={"protected": True})
    assert r.status_code == 200, r.text
    a.llm.script = [
        [("propose_set_variable", {"name": "LOG_LEVEL", "value": "error", "reason": "quiet"})],
        "ok",
    ]
    conv = await a.start("Quieter please", dev)
    [p] = conv["proposals"]
    assert (p["status"], p["auto_approved"]) == ("open", False)
    plain = (await a.api.get(f"{ENV}/variables", a.owner)).json()["variables"]
    assert {v["name"]: v["value"] for v in plain}["LOG_LEVEL"] == "warn"


async def test_alert_rule_proposals(a: A) -> None:
    await a.api.patch("/orgs/acme", a.owner, json={"ai_auto_approve": ["create_alert_rule"]})
    dev = await a.api.add_member(a.owner, "acme", "dev@example.com", "developer")
    a.llm.script = [
        [("propose_alert_rule", {"name": "Down", "metric": "down", "reason": "x"})],
        "ok",
    ]
    conv = await a.start("Tell me when it is down", dev)
    [call] = conv["turns"][0]["tool_calls"]
    assert "alerts:write" in call["summary"]  # developers cannot add alert rules

    a.llm.script = [
        [("propose_alert_rule", {"name": "Latency", "metric": "latency", "threshold": 2,
                                 "reason": "slow pages"}),
         ("propose_alert_rule", {"name": "Down", "metric": "down", "threshold": 5,
                                 "duration_minutes": 2, "notify": False, "reason": "outages"})],
        "ok",
    ]  # fmt: skip
    conv = await a.start("Tell me when it is down")
    calls = conv["turns"][0]["tool_calls"]
    assert not calls[0]["ok"]  # local deployments cannot measure latency
    assert "latency cannot be measured" in calls[0]["summary"]
    [p] = conv["proposals"]
    assert p["kind"] == "create_alert_rule"
    assert p["auto_approved"] is True
    assert p["payload"]["threshold"] == 0  # "down" has no threshold
    rules = (await a.api.get(f"{ENV}/alerts", a.owner)).json()["rules"]
    assert [(r["name"], r["metric"], r["duration_minutes"]) for r in rules] == [("Down", "down", 2)]
    assert p["result"]["rule_id"] == rules[0]["id"]


async def test_app_sizes(a: A) -> None:
    dev = await a.api.add_member(a.owner, "acme", "dev@example.com", "developer")
    r = await a.api.patch(ENV, dev, json={"app_size": "large"})
    assert r.status_code == 403  # it changes the AWS bill: infra:write
    assert (await a.api.patch(ENV, dev, json={"protected": True})).status_code == 200
    for bad in ({"app_size": "huge"}, {"app_tasks": 0}, {"app_tasks": 5}):
        assert (await a.api.patch(ENV, a.owner, json=bad)).status_code == 422
    r = await a.api.patch(ENV, a.owner, json={"app_size": "medium", "app_tasks": 2})
    assert r.status_code == 200, r.text
    assert (r.json()["app_size"], r.json()["app_tasks"]) == ("medium", 2)

    # The assistant only proposes sizes for environments on ECS.
    a.llm.script = [[("propose_app_size", {"size": "large", "reason": "cpu"})], "ok"]
    conv = await a.start("Bigger?")
    [call] = conv["turns"][0]["tool_calls"]
    assert (call["ok"], call["summary"]) == (
        False, "App sizes apply to environments that run on ECS (AWS) only.",
    )  # fmt: skip
