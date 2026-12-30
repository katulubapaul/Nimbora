from __future__ import annotations

from typing import Any

from nimbora.modules.deployments import aws_ecs

NEW, OLD = (
    "arn:aws:ecs:eu-west-1:1:task-definition/nimbora-x:2",
    "arn:aws:ecs:eu-west-1:1:task-definition/nimbora-x:1",
)


class FakeEcs:
    def __init__(self, deployments: list[dict[str, Any]] | None, current: str) -> None:
        self.deployments, self.current = deployments, current

    def describe_services(self, **_: Any) -> dict[str, Any]:
        if self.deployments is None:
            return {"services": []}
        return {"services": [{"taskDefinition": self.current, "deployments": self.deployments}]}


def state(deployments: list[dict[str, Any]] | None, current: str = NEW) -> aws_ecs.Rollout:
    return aws_ecs.rollout(
        FakeEcs(deployments, current), cluster="c", service="s", task_definition=NEW
    )


def test_completed_only_when_ours_is_primary_and_completed() -> None:
    assert (
        state([{"taskDefinition": NEW, "status": "PRIMARY", "rolloutState": "COMPLETED"}]).state
        == "completed"
    )
    in_progress = [
        {"taskDefinition": NEW, "status": "PRIMARY", "rolloutState": "IN_PROGRESS"},
        {"taskDefinition": OLD, "status": "ACTIVE", "rolloutState": "COMPLETED"},
    ]
    assert state(in_progress).state == "in_progress"


def test_circuit_breaker_rollback_is_a_failure_with_reason() -> None:
    out = state([
        {"taskDefinition": NEW, "status": "ACTIVE", "rolloutState": "FAILED", "rolloutStateReason": "tasks failed"},
        {"taskDefinition": OLD, "status": "PRIMARY", "rolloutState": "COMPLETED"},
    ])  # fmt: skip
    assert (out.state, out.reason) == ("failed", "tasks failed")


def test_replaced_or_missing() -> None:
    old_only = [{"taskDefinition": OLD, "status": "PRIMARY", "rolloutState": "COMPLETED"}]
    # Right after the update the list may still show only the old deployment: keep waiting.
    assert state(old_only, current=NEW).state == "in_progress"
    # The service points elsewhere: rolled back or superseded.
    assert state(old_only, current=OLD).state == "failed"
    assert state(None).state == "failed"
    assert state([]).state == "in_progress"


def test_database_password_is_a_secret_reference() -> None:
    db = aws_ecs.Database(
        "db.internal", 5432, "app", "app", "arn:aws:secretsmanager:eu-west-1:1:secret:rds!db-x"
    )
    plain, secrets = aws_ecs.database_environment(db)
    names = {e["name"] for e in plain}
    assert names == {"PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGSSLMODE"}
    assert secrets == [{"name": "PGPASSWORD", "valueFrom": f"{db.secret_arn}:password::"}]
