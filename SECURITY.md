# Security policy

## Supported versions

Nimbora is pre-release. Security fixes are made on `main` only until the first tagged release.

## Reporting a vulnerability

Please do not open public issues for security problems.

Report privately through GitHub's private vulnerability reporting:
**Security → Report a vulnerability** on this repository.

Include what you found, steps to reproduce, the affected commit or version, and the impact you
expect. We aim to acknowledge reports within 3 business days and to agree on a disclosure
timeline with you. We credit reporters who want to be credited.

## Scope

In scope: the Nimbora API, web app, workers, Docker images, Compose and deployment manifests,
and any infrastructure templates Nimbora generates.

Out of scope: vulnerabilities in third-party dependencies without a demonstrated impact on
Nimbora (please report those upstream), and issues that require an already-compromised host
operator account.

## Design references

- [Threat model](docs/security/threat-model.md)
- [Security standards](docs/security/security-standards.md)
