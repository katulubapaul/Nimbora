# ADR-0004: Provider-neutral resource specs with provider plugins

- Status: accepted (implementation in Phase 4)

## Context

AWS is the first provider; Azure and Google Cloud must follow without rewriting the core.

## Decision

- The core models provider-neutral resources (`service`, `postgres`, `redis`, `bucket`, `cdn`,
  `domain`). Each has a versioned Pydantic spec.
- Providers implement Python `Protocol` interfaces (`CredentialBroker`, `ComputeTarget`,
  `DatabaseOffering`, `DnsProvider`, `CostSource`, …) and translate specs to OpenTofu modules.
- Provider-specific knobs live in `provider_options`, validated by the provider's own schema.
- OpenTofu state lives in the user's cloud account.

## Consequences

- Some provider-specific features are only reachable through `provider_options` in Advanced Mode.
- A conformance test suite per interface keeps providers consistent.
