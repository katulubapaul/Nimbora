"""Assistant activities (worker side): gather, redact, ask the model, store the answer."""

from __future__ import annotations

import json
import uuid
from typing import Any

import anyio
from sqlalchemy import select
from temporalio import activity

from nimbora.core import crypto
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.logging import get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.assistant import endpoint, prompt, providers, tools
from nimbora.modules.assistant.models import Conversation, Explanation, OrgAiEndpoint, Turn
from nimbora.modules.assistant.redact import redact
from nimbora.modules.assistant.workflow_types import ACT_ANSWER, ACT_EXPLAIN, ExplainRef, TurnRef
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.builds import service as builds
from nimbora.modules.deployments import service as deployments
from nimbora.modules.identity.schemas import Principal
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs import service as orgs
from nimbora.modules.projects import service as projects
from nimbora.modules.variables import runtime as variables
from nimbora.modules.variables import service as variables_keys

_SYSTEM = Actor(type="system")
_log = get_logger("nimbora.assistant")
MAX_STEPS = 6  # model calls per question
MAX_TOOL_CALLS = 8  # per question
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

    async def _config(self, db: Any, org: uuid.UUID) -> providers.ProviderConfig:
        """Where this organization's model calls go (decrypting its own endpoint, if any)."""
        settings = self.runtime.settings
        row = await db.get(OrgAiEndpoint, org)
        if row is None:
            return providers.instance_config(settings)
        if not settings.ai_org_endpoints_enabled:
            raise providers.ProviderError(endpoint.DISABLED)
        kek = variables_keys.kek(settings)
        if kek is None:
            raise providers.ProviderError("NIMBORA_SECRETS_KEY is not set on the worker.")
        try:
            key = await variables_keys.data_key(db, org, kek, create=False)
            url = crypto.open_(key, row.url_ciphertext, endpoint.associated_data(org, "url"))
            api_key = (
                crypto.open_(key, row.key_ciphertext, endpoint.associated_data(org, "key"))
                if row.key_ciphertext
                else None
            )
        except crypto.CryptoError as exc:
            raise providers.ProviderError(
                "The organization's AI endpoint could not be decrypted."
            ) from exc
        return providers.ProviderConfig(
            "openai", row.model, url.decode(), api_key.decode() if api_key else None,
            "organization", allow_private=settings.ai_org_endpoints_allow_private_networks,
            ca_bundle=settings.ai_org_endpoints_ca_bundle,
        )  # fmt: skip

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
                config = await self._config(db, org)
                material, known = await self._material(db, row)
                if config.api_key:
                    known.append(config.api_key)
            except providers.ProviderError as exc:
                row.status, row.error, row.finished_at = "failed", str(exc)[:500], utcnow()
                await db.commit()
                return "failed"
            await db.commit()
        user = prompt.build(material)
        user, count = redact(user, known)
        try:
            answer = await providers.complete(settings, prompt.SYSTEM, user, config)
            status, content, error = "succeeded", prompt.clean_answer(answer.text), None
            provider, model = answer.provider, answer.model
        except providers.ProviderError as exc:
            status, content, error = "failed", None, str(exc)[:500]
            provider, model = config.provider, None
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

    # ------------------------------------------------------------ 6b: assistant turns

    async def _finish(self, org: uuid.UUID, turn_id: uuid.UUID, **values: Any) -> None:
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            row = await db.get(Turn, turn_id)
            if row is not None:
                for k, v in values.items():
                    setattr(row, k, v)
            await db.commit()

    async def _fail(self, org: uuid.UUID, turn_id: uuid.UUID, error: str) -> str:
        await self._finish(org, turn_id, status="failed", error=error[:500], finished_at=utcnow())
        return "failed"

    async def _prepare(
        self, org: uuid.UUID, turn_id: uuid.UUID
    ) -> (
        tuple[Turn, Conversation, tools.ToolContext, list[providers.Message], list[str],
              providers.ProviderConfig]
        | str
    ):  # fmt: skip
        """Load the turn and its history, mark it running, and build the asker's context.
        Returns an error message if the turn cannot run."""
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            turn = await db.get(Turn, turn_id)
            if turn is None or turn.status != "queued":
                await db.commit()
                return "gone"
            turn.status = "running"
            conv = await db.get(Conversation, turn.conversation_id)
            names = await projects.environment_names(db, org, conv.environment_id) if conv else None
            if conv is None or names is None:
                await db.commit()
                return "The environment no longer exists."
            if not await orgs.ai_enabled(db, org):
                await db.commit()
                return "AI is turned off for this organization."
            if turn.requested_by_user_id is None:
                await db.commit()
                return "The person who asked no longer exists."
            principal = Principal(kind="api_token", user_id=turn.requested_by_user_id,
                                  credential_id=turn.id, token_org_id=org)  # fmt: skip
            ctx = await orgs.context_for_user(
                db, org, principal=principal, allowed=frozenset(turn.permissions)
            )
            if ctx is None:
                await db.commit()
                return "The person who asked is no longer a member of this organization."
            history = list(
                (
                    await db.execute(
                        select(Turn)
                        .where(Turn.conversation_id == conv.id, Turn.status == "succeeded",
                               Turn.created_at < turn.created_at)
                        .order_by(Turn.created_at.desc())
                        .limit(prompt.MAX_HISTORY_TURNS)
                    )
                ).scalars()
            )  # fmt: skip
            try:
                config = await self._config(db, org)
            except providers.ProviderError as exc:
                await db.commit()
                return str(exc)
            known = self._instance_secrets()
            if config.api_key:
                known.append(config.api_key)
            try:
                resolved = await variables.resolve(
                    db, self.runtime.settings, org, conv.environment_id
                )
                known += list(resolved.secrets.values())
            except variables.VariablesUnavailableError:
                pass
            messages: list[providers.Message] = []
            for old in reversed(history):
                messages += [providers.Message("user", old.question),
                             providers.Message("assistant", old.answer or "")]  # fmt: skip
            messages.append(providers.Message("user", turn.question))
            tctx = tools.ToolContext(
                db=db, ctx=ctx, runtime=self.runtime, project_slug=names[0], env_name=names[1],
                project_id=conv.project_id, environment_id=conv.environment_id,
                conversation_id=conv.id, turn_id=turn.id,
            )  # fmt: skip
            await db.commit()
        return turn, conv, tctx, messages, known, config

    @staticmethod
    def _fit(messages: list[providers.Message], system: str) -> list[providers.Message]:
        """Keep the prompt within budget: drop old history first, then shorten old results."""

        def size() -> int:
            return len(system) + sum(len(m.text) + 200 for m in messages)

        while size() > prompt.MAX_CHAT_PROMPT_CHARS and len(messages) > 1 and (
            messages[0].role == "user" and messages[1].role == "assistant"
            and not messages[1].tool_calls and len(messages) > 3
        ):  # fmt: skip
            del messages[:2]
        for i, m in enumerate(messages):
            if size() <= prompt.MAX_CHAT_PROMPT_CHARS:
                break
            if m.role == "tool":
                messages[i] = providers.Message(
                    "tool", "[removed to save space]", tool_call_id=m.tool_call_id,
                    is_error=m.is_error,
                )  # fmt: skip
        return messages

    async def _call_tool(
        self, tctx: tools.ToolContext, org: uuid.UUID, call: providers.ToolCall
    ) -> tuple[str, bool, dict[str, Any]]:
        """(content for the model, is_error, record for the turn). Each call gets its own
        session: proposals are committed as they are made."""
        record: dict[str, Any] = {
            "name": call.name[:64],
            "arguments": {k: (str(v)[:200] if not isinstance(v, int | bool) else v)
                          for k, v in list((call.arguments or {}).items())[:10]},
            "kind": tools.REGISTRY[call.name].kind if call.name in tools.REGISTRY else None,
        }  # fmt: skip
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            tctx.db = db
            try:
                outcome = await tools.run(tctx, call.name, call.arguments)
            except tools.ToolRefused as exc:
                await db.rollback()
                record.update(ok=False, summary=str(exc)[:300])
                return json.dumps({"error": str(exc)[:1000]}), True, record
            except Exception as exc:
                await db.rollback()
                record.update(ok=False, summary="The tool failed.")
                _log.warning("assistant_tool_failed", tool=call.name, error_type=type(exc).__name__)
                return json.dumps({"error": "The tool failed."}), True, record
            await db.commit()
        record.update(ok=True, summary=outcome.summary[:300])
        if outcome.proposal_id:
            record["proposal_id"] = str(outcome.proposal_id)
        return tools.dump(outcome.content), False, record

    @activity.defn(name=ACT_ANSWER)
    async def answer(self, ref: TurnRef) -> str:
        org, turn_id = uuid.UUID(ref.org_id), uuid.UUID(ref.turn_id)
        settings = self.runtime.settings
        prepared = await self._prepare(org, turn_id)
        if prepared == "gone":
            return "gone"
        if isinstance(prepared, str):
            return await self._fail(org, turn_id, prepared)
        _, _, tctx, messages, known, config = prepared
        marker = prompt.new_marker()
        system = prompt.assistant_system(tctx.project_slug, tctx.env_name, marker)
        specs = [t.spec() for t in tools.available(tctx.ctx)]
        records: list[dict[str, Any]] = []
        sent = redactions = 0
        # What the person typed may contain secrets too: redact everything sent.
        clean: list[providers.Message] = []
        for m in messages:
            text, n = redact(m.text, known)
            redactions += n
            clean.append(providers.Message(m.role, text))
        messages = clean
        provider: str = config.provider
        model: str | None = None
        text = ""
        try:
            for step in range(MAX_STEPS):
                messages = self._fit(messages, system)
                sent += len(system) + sum(len(m.text) for m in messages)
                reply = await providers.chat(settings, system, messages, specs, config)
                provider, model, text = reply.provider, reply.model, reply.text
                if not reply.tool_calls:
                    break
                messages.append(providers.Message("assistant", reply.text, reply.tool_calls))
                for call in reply.tool_calls:
                    if len(records) >= MAX_TOOL_CALLS:
                        content, is_error = (
                            json.dumps(
                                {"error": "No more tool calls for this question; answer now."}
                            ),
                            True,
                        )
                    else:
                        content, is_error, record = await self._call_tool(tctx, org, call)
                        records.append(record)
                    content, n = redact(content, known)
                    redactions += n
                    messages.append(providers.Message(
                        "tool", prompt.wrap_result(marker, content), tool_call_id=call.id,
                        is_error=is_error,
                    ))  # fmt: skip
                await self._finish(org, turn_id, tool_calls=list(records))
                if step == MAX_STEPS - 1:
                    text = (text + "\n\n" if text else "") + (
                        "(The assistant stopped after using all its steps for this question.)"
                    )
        except providers.ProviderError as exc:
            await self._finish(
                org, turn_id, status="failed", error=str(exc)[:500], tool_calls=records,
                provider=provider, model=model, input_chars=sent, redactions=redactions,
                finished_at=utcnow(),
            )  # fmt: skip
            return "failed"
        answer = prompt.clean_answer(text)
        if not answer and not any(r.get("proposal_id") for r in records):
            return await self._fail(org, turn_id, "The AI provider returned an empty answer.")
        await self._finish(
            org, turn_id, status="succeeded", answer=answer or "(See the proposal below.)",
            tool_calls=records, provider=provider, model=model, input_chars=sent,
            redactions=redactions, finished_at=utcnow(),
        )  # fmt: skip
        return "succeeded"

    def all(self) -> list[object]:
        return [self.explain, self.answer]
