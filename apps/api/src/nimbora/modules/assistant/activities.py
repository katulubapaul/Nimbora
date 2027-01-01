"""Assistant activities (worker side): gather, redact, ask the model, store the answer."""

from __future__ import annotations

import uuid

import anyio
from temporalio import activity

from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.runtime import Runtime
from nimbora.modules.assistant import prompt, providers
from nimbora.modules.assistant.models import Explanation
from nimbora.modules.assistant.redact import redact
from nimbora.modules.assistant.workflow_types import ACT_EXPLAIN, ExplainRef
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.builds import service as builds
from nimbora.modules.deployments import service as deployments
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs import service as orgs
from nimbora.modules.variables import runtime as variables

_SYSTEM = Actor(type="system")
_META = RequestMeta(request_id=None, ip=None, user_agent=None)


class AssistantActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    def _instance_secrets(self) -> list[str]:
        s = self.runtime.settings
        values = [s.secret_key, s.registry_password, s.deploy_agent_token, s.secrets_key,
                  s.ai_openai_api_key, s.github_client_secret, s.github_webhook_secret,
                  s.smtp_password]  # fmt: skip
        return [v.get_secret_value() for v in values if v is not None]

    async def _log_tail(self, key: str) -> str:
        try:
            path = anyio.Path(self.runtime.artifacts.path_for(key))
        except Exception:
            return ""
        if not await path.exists():
            return ""
        size = (await path.stat()).st_size
        async with await anyio.open_file(path, "rb") as f:
            await f.seek(max(0, size - prompt.MAX_LOG_CHARS * 2))
            data = await f.read()
        return data.decode("utf-8", errors="replace")[-prompt.MAX_LOG_CHARS :]

    async def _material(self, db: object, row: Explanation) -> tuple[prompt.Material, list[str]]:
        org = row.org_id
        known = self._instance_secrets()
        if row.target_type == "build":
            ctx = await builds.failure_context(db, org, row.target_id)  # type: ignore[arg-type]
            if ctx is None:
                raise providers.ProviderError("The build no longer exists.")
            _, _, error, build_spec, log_key = ctx
            return prompt.Material("build", error, build_spec, await self._log_tail(log_key)), known
        dctx = await deployments.failure_context(db, org, row.target_id)  # type: ignore[arg-type]
        if dctx is None:
            raise providers.ProviderError("The deployment no longer exists.")
        _, env_id, _, error, build_id = dctx
        spec: dict[str, object] = {}
        if build_id is not None:
            bctx = await builds.failure_context(db, org, build_id)  # type: ignore[arg-type]
            spec = bctx[3] if bctx else {}
        kind, _, _ = await infra.environment_target(db, org, env_id)  # type: ignore[arg-type]
        try:  # the environment's secrets may appear in the app's output: remove them
            resolved = await variables.resolve(db, self.runtime.settings, org, env_id)  # type: ignore[arg-type]
            known += list(resolved.secrets.values())
        except variables.VariablesUnavailableError:
            pass
        target = {"local": "local Docker host", "aws": "AWS ECS Fargate", "site": "S3 + CloudFront"}
        return prompt.Material("deployment", error, spec, "", target.get(kind, kind)), known

    @activity.defn(name=ACT_EXPLAIN)
    async def explain(self, ref: ExplainRef) -> str:
        org = uuid.UUID(ref.org_id)
        settings = self.runtime.settings
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            row = await db.get(Explanation, uuid.UUID(ref.explanation_id))
            if row is None or row.status != "queued":
                await db.commit()
                return "gone"
            row.status = "running"
            try:
                if not await orgs.ai_enabled(db, org):
                    raise providers.ProviderError("AI is turned off for this organization.")
                material, known = await self._material(db, row)
            except providers.ProviderError as exc:
                row.status, row.error, row.finished_at = "failed", str(exc)[:500], utcnow()
                await db.commit()
                return "failed"
            await db.commit()
        user = prompt.build(material)
        user, count = redact(user, known)
        try:
            answer = await providers.complete(settings, prompt.SYSTEM, user)
            status, content, error = "succeeded", prompt.clean_answer(answer.text), None
            provider, model = answer.provider, answer.model
        except providers.ProviderError as exc:
            status, content, error = "failed", None, str(exc)[:500]
            provider, model = settings.ai_provider, None
        if status == "succeeded" and not content:
            status, error = "failed", "The AI provider returned an empty answer."
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            row = await db.get(Explanation, uuid.UUID(ref.explanation_id))
            if row is not None:
                row.status, row.content, row.error = status, content, error
                row.provider, row.model = provider, model
                row.input_chars, row.redactions = len(user), count
                row.finished_at = utcnow()
            await db.commit()
        return status

    def all(self) -> list[object]:
        return [self.explain]
