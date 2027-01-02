"""Register task definitions, update ECS services, and read rollouts. Synchronous (boto3)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

CPU, MEMORY = 256, 512  # the default size ("small", core.app_sizes)


class EcsError(Exception):
    """Messages are safe to show."""


@dataclass(frozen=True, slots=True)
class Rollout:
    state: str  # "in_progress", "completed", or "failed"
    reason: str | None = None


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


@dataclass(frozen=True, slots=True)
class Database:
    host: str
    port: int
    name: str
    username: str
    secret_arn: str


def database_environment(db: Database) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Plain settings and ECS secrets for the app. ECS reads the password from Secrets Manager
    when the task starts, so it never appears in the task definition, Nimbora, or OpenTofu."""
    plain = [
        {"name": "PGHOST", "value": db.host},
        {"name": "PGPORT", "value": str(db.port)},
        {"name": "PGDATABASE", "value": db.name},
        {"name": "PGUSER", "value": db.username},
        {"name": "PGSSLMODE", "value": "require"},
    ]
    secrets = [{"name": "PGPASSWORD", "valueFrom": f"{db.secret_arn}:password::"}]
    return plain, secrets


def register_task_definition(
    ecs: Any, *, family: str, image: str, port: int, execution_role_arn: str, log_group: str,
    region: str, release_version: int, database: Database | None = None,
    variables: dict[str, str] | None = None, secret_refs: dict[str, str] | None = None,
    cpu: int = CPU, memory: int = MEMORY,
) -> str:  # fmt: skip
    """``variables`` are the app's plain variables; ``secret_refs`` map secret names to
    Secrets Manager ``valueFrom`` references (values never enter the task definition)."""
    environment = [{"name": k, "value": v} for k, v in sorted((variables or {}).items())]
    secrets = [{"name": k, "valueFrom": v} for k, v in sorted((secret_refs or {}).items())]
    environment.append({"name": "PORT", "value": str(port)})
    if database is not None:
        plain, db_secrets = database_environment(database)
        environment += plain
        secrets += db_secrets
    try:
        out = ecs.register_task_definition(
            family=family,
            requiresCompatibilities=["FARGATE"],
            networkMode="awsvpc",
            cpu=str(cpu),
            memory=str(memory),
            executionRoleArn=execution_role_arn,  # pulls the image and writes logs; no task role
            runtimePlatform={"operatingSystemFamily": "LINUX", "cpuArchitecture": "X86_64"},
            containerDefinitions=[
                {
                    "name": "app",
                    "image": image,  # repository@sha256:… — pinned to the release
                    "essential": True,
                    "portMappings": [{"containerPort": port, "protocol": "tcp"}],
                    "environment": environment,
                    "secrets": secrets,
                    "logConfiguration": {
                        "logDriver": "awslogs",
                        "options": {
                            "awslogs-group": log_group,
                            "awslogs-region": region,
                            "awslogs-stream-prefix": "app",
                        },
                    },
                    "linuxParameters": {"capabilities": {"drop": ["ALL"]}},
                }
            ],
            tags=[
                {"key": "managed-by", "value": "nimbora"},
                {"key": "nimbora-release", "value": str(release_version)},
            ],
        )
    except ClientError as exc:
        raise EcsError(f"ECS refused the task definition ({_code(exc) or 'error'}).") from exc
    except BotoCoreError as exc:
        raise EcsError("Nimbora could not reach ECS. Try again.") from exc
    return str(out["taskDefinition"]["taskDefinitionArn"])


def update_service(
    ecs: Any,
    *,
    cluster: str,
    service: str,
    task_definition: str,
    target_group_arn: str,
    port: int,
    desired_count: int = 1,
) -> None:
    try:
        ecs.update_service(
            cluster=cluster,
            service=service,
            taskDefinition=task_definition,
            desiredCount=desired_count,
            loadBalancers=[
                {"targetGroupArn": target_group_arn, "containerName": "app", "containerPort": port}
            ],
            healthCheckGracePeriodSeconds=60,
            forceNewDeployment=True,
        )
    except ClientError as exc:
        raise EcsError(f"ECS refused the service update ({_code(exc) or 'error'}).") from exc
    except BotoCoreError as exc:
        raise EcsError("Nimbora could not reach ECS. Try again.") from exc


def rollout(ecs: Any, *, cluster: str, service: str, task_definition: str) -> Rollout:
    """The state of the rollout to ``task_definition``.

    ECS reports one deployment per task definition. With the circuit breaker, a failed rollout
    becomes FAILED while ECS returns the PRIMARY deployment to the previous revision.
    """
    try:
        out = ecs.describe_services(cluster=cluster, services=[service])
    except (ClientError, BotoCoreError):
        return Rollout("in_progress")  # transient: the caller keeps polling until its deadline
    services = out.get("services") or []
    if not services:
        return Rollout("failed", "The ECS service no longer exists.")
    deployments = services[0].get("deployments") or []
    ours = [d for d in deployments if d.get("taskDefinition") == task_definition]
    if not ours:
        # The deployment list can briefly lag the update. Only when the service itself points
        # at another revision (a rollback or a newer deployment) is ours gone for good.
        current = services[0].get("taskDefinition")
        if current and current != task_definition:
            return Rollout("failed", "ECS replaced this deployment with another revision.")
        return Rollout("in_progress")
    state = str(ours[0].get("rolloutState") or "IN_PROGRESS")
    if state == "COMPLETED" and ours[0].get("status") == "PRIMARY":
        return Rollout("completed")
    if state == "FAILED":
        return Rollout("failed", str(ours[0].get("rolloutStateReason") or "") or None)
    return Rollout("in_progress")
