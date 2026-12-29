---
inclusion: always
---

# Repository structure and module boundaries

```
apps/api/                 FastAPI modular monolith (Python package `nimbora`)
  src/nimbora/core/       Cross-cutting: config, logging, errors, middleware, db, redis
  src/nimbora/modules/    Domain modules, one package per bounded context
  src/nimbora/api/        HTTP router composition (versioned: /api/v1)
  migrations/             Alembic migrations
  tests/unit, tests/integration
apps/web/                 Next.js frontend
deploy/compose/           Docker Compose for local development and single-host self-hosting
docs/                     Product, architecture, security, ADRs, roadmap
.kiro/specs/              Spec-driven development: one folder per feature/phase
```

## Module rules (enforced by import-linter)

- `nimbora.core` must not import from `nimbora.modules` or `nimbora.api`.
- Modules must not import other modules' `models` (forbidden contracts).
- A module exposes its public surface via `nimbora.modules.<name>` (`__init__.py`, `service.py`,
  `schemas.py`). Other modules import only that surface, never another module's `models.py`
  or `repository.py`.
- Each module owns its tables. Cross-module data access goes through the owning module's service.
- Module layout: `router.py` (HTTP), `schemas.py` (Pydantic I/O), `service.py` (business logic and
  DB access), `models.py` (SQLAlchemy), `deps.py` (FastAPI dependencies), `workflows.py`
  (Temporal, when needed). Split DB access into `repository.py` when a service grows large.
- Module dependency order (enforced): `projects → orgs → identity → audit`. New modules join this
  order in `pyproject.toml`. Flows spanning modules the wrong way (e.g. sign-up) live in
  `nimbora.api`.
- Org-scoped routes take `ctx: <Permission alias>` from `nimbora.modules.orgs.deps`
  (e.g. `ProjectWrite`). That dependency authorizes the request and sets the RLS tenant.
- Handlers that write call `await db.commit()` explicitly. Do not query after commit in an
  org-scoped request: the RLS tenant setting is transaction-local.
- Cloud provider code lives in `nimbora.modules.providers.<provider>` behind interfaces defined in
  `nimbora.modules.providers.base`.

## Naming

- API paths: plural nouns, kebab-case, `/api/v1/orgs/{org_id}/projects`.
- JSON fields: `snake_case`. IDs: UUIDv7 strings, optionally type-prefixed in UI only.
- Database: `snake_case`, plural table names, `created_at`/`updated_at` `timestamptz`.
