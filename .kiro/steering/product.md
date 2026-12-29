---
inclusion: always
---

# Nimbora product context

Nimbora is an open-source (MIT), self-hostable, AI-assisted control plane for deploying,
operating, securing, and scaling applications on infrastructure the user owns.

## Audiences

- **Simple Mode**: non-technical users and AI builders. Opinionated defaults, plain-language
  explanations, guided approvals. Never hides what will be created or what it costs.
- **Advanced Mode**: developers, DevOps engineers, cloud architects. Full visibility into plans,
  OpenTofu diffs, workflow history, policies, raw logs and metrics.

Both modes use the same API and the same workflows. Simple Mode is a presentation layer, not a
separate code path with weaker checks.

## Non-negotiables

1. Users keep control of their infrastructure, credentials, and data. Nimbora runs in the user's
   environment and provisions into the user's cloud accounts.
2. AI proposes, humans approve, workflows execute. AI agents never run shell commands, never hold
   cloud credentials, and never call cloud APIs directly. They call typed, permission-checked,
   audited tools that create *proposals*; sensitive proposals require human approval.
3. No fake features. Unbuilt functionality is not shown as working in the UI, docs, or API.
   If something is a stub, it says so and returns `501 Not Implemented`.
4. Cloud-agnostic core. Provider-specific code lives behind provider interfaces. AWS is first.
5. Modular monolith first. No new services unless a documented ADR justifies it.
6. Kubernetes is optional, never required for simple deployments.

## Roadmap phases

See `docs/roadmap.md`. Only work on the phase that is currently in progress unless asked.
