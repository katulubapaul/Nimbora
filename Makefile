# Developer entry points. Requires: uv, Python 3.13 (uv can install it), Node 22+, pnpm.
.DEFAULT_GOAL := help
API := apps/api
WEB := apps/web
COMPOSE := docker compose -f deploy/compose/docker-compose.yml

.PHONY: help setup lint format typecheck test test-api test-web build check up down services migrate

help: ## Show targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-12s %s\n", $$1, $$2}'

setup: ## Install API and web dependencies
	cd $(API) && uv sync --frozen
	cd $(WEB) && pnpm install --frozen-lockfile

lint: ## Lint and check formatting and module boundaries
	cd $(API) && uv run ruff check . && uv run ruff format --check . && uv run lint-imports
	cd $(WEB) && pnpm lint

format: ## Auto-format the API code
	cd $(API) && uv run ruff check --fix . && uv run ruff format .

typecheck: ## Static type checks
	cd $(API) && uv run mypy
	cd $(WEB) && pnpm typecheck

test-api: ## API tests (integration tests need NIMBORA_TEST_DATABASE_URL / NIMBORA_TEST_REDIS_URL)
	cd $(API) && uv run pytest --cov

test-web: ## Web unit tests
	cd $(WEB) && pnpm test

test: test-api test-web ## All tests

build: ## Production build of the web app
	cd $(WEB) && pnpm build

check: lint typecheck test build ## Everything CI runs except image builds and audits

services: ## Start only Postgres and Valkey for local development
	$(COMPOSE) up -d postgres valkey

migrate: ## Apply database migrations
	cd $(API) && uv run alembic upgrade head

up: ## Build and start the whole stack
	$(COMPOSE) up -d --build

down: ## Stop the stack (data volumes are kept)
	$(COMPOSE) down
