# ADR-0003: AI agents propose; workflows execute

- Status: accepted (implementation in Phase 6)

## Context

AI agents are useful for analysis and recommendations but are susceptible to prompt injection
(repository content, logs, issue text) and to producing plausible but wrong actions.

## Decision

- Agents only call registered tools. Each tool is classified `read` or `propose`.
- `propose` tools create a `proposal` record. Proposals go through the same policy evaluation,
  approval, Temporal workflow, and audit trail as human-initiated changes.
- Agents never receive cloud credentials, shell access, or direct database access.
- Tool calls are authorized with the invoking user's permissions (an agent cannot do more than
  the user could) and audited with `actor_type = agent`.

## Consequences

- AI features are slower to "act" than an autonomous agent; that is intentional.
- Low-risk proposals can be auto-approved only if an org policy explicitly allows it.
