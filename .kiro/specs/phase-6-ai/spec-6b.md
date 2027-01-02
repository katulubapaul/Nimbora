# Phase 6b: Environment assistant with proposals

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| What | An **assistant per environment**: a person asks a question in plain language; the model can call Nimbora's registered tools to look at the environment, answers in plain text, and can **propose** a change. A proposal changes nothing until a person approves it. ADR-0003 applies: tools are classified `read` or `propose`; there is no other way for the model to act. |
| Conversations | An environment has conversations; a conversation has turns (one question, one answer). Earlier turns' questions and answers (not their tool results) are sent as history, at most the last 6 turns. |
| Read tools | `environment_status` (target, live release, last deployment), `list_deployments` (last 10), `list_releases` (last 10), `list_variables` (names, secret or not, plain values; never secret values), `read_logs` (last hour, at most 200 lines, optional search), `read_metrics` (last hour), `list_alerts` (rules and their state), `get_vulnerabilities` (the live release's scan), `get_costs` (the environment's cost), `get_database` (size and status). Each reuses the API's own read code. |
| Propose tools | `propose_set_variable` (a plain variable; never a secret, and not the database variables Nimbora sets), `propose_delete_variable`, `propose_rollback` (to an earlier release of this environment), `propose_database_size` (instance class `db.t4g.micro/small/medium`, storage that only grows). Tools are bound to the conversation's environment: the model cannot name another one. At most 3 proposals per turn and 20 open per environment. |
| Authorization | Tool calls run as the person who asked: their effective permissions when they asked (API tokens keep their narrowed scopes), intersected with their role at the time of the call (a removed member's turn stops). Each tool needs the permission its API route needs (`logs:read` for logs, `infra:read` for the database, `variables:write` to propose a variable change, `deployment:write` for a rollback, `infra:write` for a database change). Asking needs `deployment:write` (it costs money). |
| Approval | Approving or rejecting needs a signed-in person (not an API token) with the permission of the change. Approval runs the change through the same service code as the UI: a variable change is saved (it takes effect on the next deployment), a rollback becomes a deployment (protected environments still wait for a deployment approval), a database size change becomes an infrastructure plan (which still needs `infra:approve`). If the change fails its checks, the proposal stays open and the error is shown. Proposals expire after 24 hours. |
| Audit | `ai.ask` (the person), `ai.propose` (actor type `agent`, on behalf of the person who asked), `ai.proposal.approve` / `ai.proposal.reject` (the person deciding, with the resulting deployment or plan), then the change's own event (for example `variable.set`). |
| Injection | Everything a tool returns is redacted (6a rules plus the environment's secret values) and placed between random markers that the system prompt marks as untrusted data. The model's text answer is shown as plain text. A proposal is shown to the approver from the stored, validated payload, never from the model's prose, with a warning that an AI wrote it. |
| Storage | Questions, answers, and the list of tool calls (name, arguments, short outcome) are stored (RLS) and can be deleted with the conversation. Tool results and prompts are not stored. |
| Limits | `AI_ASSISTANT_TURNS_PER_HOUR` (30) per organization; at most 6 model calls and 8 tool calls per turn; tool results at most 6 KiB each; prompt at most 64 KiB; question at most 2000 characters; one running turn per conversation. |
| Providers | The 6a providers with tool calling: OpenAI-compatible `tools` / `tool_calls`, and the Bedrock Converse `toolConfig` / `toolUse`. |
| Not verified | The OpenAI-compatible path is tested against a local fake server that returns scripted tool calls; the Bedrock path against botocore's stubber. No real model is called in tests, so how well a real model uses the tools is not tested. |

## Tasks
- [x] 1. Settings, migration 0017 (`ai_conversations`, `ai_turns`, `ai_proposals`, RLS).
- [x] 2. Provider tool calling (OpenAI-compatible, Bedrock).
- [x] 3. Tool registry: read and propose tools, authorization as the asker.
- [x] 4. Turn workflow and activity; proposals; approval and rejection through the normal services.
- [x] 5. API: conversations, turns, proposals.
- [x] 6. Web: assistant on the environment page; proposals with approve and reject.
- [x] 7. Tests and docs (threat model, API contracts, data model, roadmap).
