# Contributing to Nimbora

Thanks for helping. This guide covers how work is planned, how to set up, and what a mergeable
change looks like.

## How work is planned

Nimbora uses spec-driven development. Each feature or phase has a folder in `.kiro/specs/` with:

1. `requirements.md`: user stories and acceptance criteria (EARS style).
2. `design.md`: how it will be built, including data model, API, and threats addressed.
3. `tasks.md`: an ordered checklist that links back to requirements.

For anything larger than a bug fix, open an issue or a draft PR with the spec first. Project-wide
rules live in `.kiro/steering/` (product, tech, structure, security, testing) and apply to all
contributions, whether written by people or AI assistants.

## Setup

See [docs/development/getting-started.md](docs/development/getting-started.md). In short:

```bash
make setup          # uv sync + pnpm install
make services       # Postgres + Valkey via Docker Compose
make check          # lint, types, boundaries, tests, web build
```

## Branches, commits, pull requests

- Branch from `main`: `feat/<topic>`, `fix/<topic>`, `docs/<topic>`, `chore/<topic>`.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/):
  `feat(api): add readiness endpoint`.
- Pull requests target `main`, fill in the template, and must pass CI.
- Keep PRs focused. Refactors go in separate PRs from behavior changes.

## Definition of done

- `make check` passes locally and CI is green.
- New behavior has tests, including negative cases for anything security-relevant
  (unauthenticated, other organization, insufficient role, invalid input).
- Integration tests run against real Postgres and Redis/Valkey; do not mock the database.
- Docs and specs are updated in the same PR.
- Nothing is described as working unless a test shows it works. Unfinished endpoints return
  `501 Not Implemented`, and the UI does not present them as available.

## Code standards

- Backend: typed (`mypy --strict`), `ruff` clean, module boundaries enforced by `import-linter`.
  See `.kiro/steering/structure.md` for module layout.
- Frontend: TypeScript strict, validate API responses with `zod`, server components by default.
- Security rules: `.kiro/steering/security.md` and `docs/security/security-standards.md`.
- New dependencies need a short justification in the PR description.

## Code of conduct

Participation is governed by [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
