# Phase 6a: Explain failures (read-only AI)

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| What | **Explain** on a failed build or a failed deployment: a short explanation of the likely cause and what to try, written by a language model from what Nimbora already has. Nothing else in 6a: no chat, no tools, no proposals. ADR-0003 applies from the start: the model can only produce text; it cannot act. |
| Providers | Set by the operator: `AI_PROVIDER=none` (default, AI off), `bedrock` (Amazon Bedrock Converse API with Nimbora's own AWS credentials on the worker, `AI_BEDROCK_MODEL_ID`, `AI_BEDROCK_REGION`), or `openai` (any OpenAI-compatible chat completions endpoint, including self-hosted models: `AI_OPENAI_BASE_URL`, `AI_OPENAI_API_KEY`, `AI_OPENAI_MODEL`). Only the worker calls the provider. |
| Opt-in | Off per organization until an admin turns it on (`ai_enabled`, `org:write`). The setting says what is sent and to which provider. |
| What is sent | Build: the failure message, the confirmed build settings, and the last 12 KiB of the build log. Deployment: the failure message, the target (local, ECS, site), the release's build settings, and for local apps the container's last output already in the message. Never: environment variables, secrets, credentials, or other organizations' data. |
| Redaction | Before sending, on the worker: the environment's secret variable values (decrypted for this purpose only) and Nimbora's own secrets are replaced by `[redacted]`, then common secret shapes are removed (AWS access keys, private key blocks, bearer tokens, `password=`/`token=`/`secret=` values, URLs with credentials, long hex or base64 strings). Redaction is best effort for unknown formats; documented. |
| Injection | Logs are untrusted. The prompt puts them in a delimited block and tells the model to treat it as data. The model has no tools, and its answer is shown as plain text (no HTML, no clickable links) with a note that it is AI-generated and may be wrong. |
| Storage | One explanation per request (`ai_explanations`, RLS): target, status, the answer (at most 8 KiB), provider, model, how many characters were sent, who asked. The prompt itself is not stored. |
| Limits | Per organization, `AI_EXPLANATIONS_PER_HOUR` (20). Prompts at most 24 KiB; answers at most 1024 output tokens; 60-second timeout. |
| Permissions | Asking: `deployment:write` (it costs money). Reading: `project:read`. |
| Not verified | The OpenAI-compatible client runs against a local fake server in tests; the Bedrock client against botocore's stubber (moto has no Converse). No real model is called in tests, so the quality of explanations is not tested. |

## Tasks
- [x] 1. Settings, `organizations.ai_enabled`, `ai_explanations` (migration 0016, RLS).
- [x] 2. Module `nimbora.modules.assistant`: context, redaction, prompt, providers, workflow, API.
- [x] 3. Web: org setting; Explain on failed builds and deployments.
- [x] 4. Tests and docs (threat model T-09, T-10).
