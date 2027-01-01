# syntax=docker/dockerfile:1.7
# Build stage: resolve and install dependencies with uv into /app/.venv.
FROM ghcr.io/astral-sh/uv:0.14-python3.13-trixie-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# OpenTofu and the AWS provider for the worker, verified by checksum and lock file. The worker
# installs providers only from this mirror; nothing is downloaded at run time.
FROM debian:trixie-slim AS tofu
ARG TOFU_VERSION=1.13.14
ARG TARGETARCH=amd64
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /tofu
RUN curl -fsSLO "https://github.com/opentofu/opentofu/releases/download/v${TOFU_VERSION}/tofu_${TOFU_VERSION}_linux_${TARGETARCH}.tar.gz" \
    && curl -fsSLO "https://github.com/opentofu/opentofu/releases/download/v${TOFU_VERSION}/tofu_${TOFU_VERSION}_SHA256SUMS" \
    && grep " tofu_${TOFU_VERSION}_linux_${TARGETARCH}.tar.gz$" "tofu_${TOFU_VERSION}_SHA256SUMS" | sha256sum -c - \
    && tar -xzf "tofu_${TOFU_VERSION}_linux_${TARGETARCH}.tar.gz" tofu
COPY src/nimbora/modules/infra/tofu_modules /modules
# `providers mirror` checks each package against the module's lock file hashes.
RUN cd /modules/aws_network && /tofu/tofu providers mirror -platform="linux_${TARGETARCH}" /mirror

# Trivy for image vulnerability scans (Phase 5e), verified by checksum. Its vulnerability
# database is downloaded at run time into the worker's cache volume.
FROM debian:trixie-slim AS trivy
ARG TRIVY_VERSION=0.77.0
ARG TARGETARCH=amd64
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /trivy
RUN set -e; case "${TARGETARCH}" in amd64) A=64bit ;; arm64) A=ARM64 ;; *) exit 1 ;; esac; \
    F="trivy_${TRIVY_VERSION}_Linux-${A}.tar.gz"; \
    curl -fsSLO "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/${F}"; \
    curl -fsSLO "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_checksums.txt"; \
    grep " ${F}$" "trivy_${TRIVY_VERSION}_checksums.txt" | sha256sum -c -; \
    tar -xzf "${F}" trivy

# Runtime stage: no build tools, non-root user.
# Must match the Python version of the build stage: the virtualenv is copied as-is.
FROM python:3.13-slim-trixie AS runtime
# FORWARDED_ALLOW_IPS: which peers uvicorn trusts for X-Forwarded-For (override per deployment).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH" \
    NIMBORA_ENVIRONMENT=production FORWARDED_ALLOW_IPS=127.0.0.1
RUN groupadd --system --gid 10001 nimbora \
    && useradd --system --uid 10001 --gid nimbora --no-create-home --shell /usr/sbin/nologin nimbora
WORKDIR /app
COPY --from=build --chown=nimbora:nimbora /app/.venv /app/.venv
COPY --chown=nimbora:nimbora alembic.ini ./
COPY --chown=nimbora:nimbora migrations ./migrations
# Artifact store (source snapshots). Docker initializes a named volume mounted here with this
# ownership, so the non-root API and worker can write to it.
RUN mkdir -p /app/var/artifacts /app/var/build-work && chown -R nimbora:nimbora /app/var
ENV NIMBORA_ARTIFACTS_DIR=/app/var/artifacts NIMBORA_BUILD_WORK_DIR=/app/var/build-work
# BuildKit client used by the worker to talk to the isolated builder (no daemon in this image).
COPY --from=moby/buildkit:v0.35.2 /usr/bin/buildctl /usr/local/bin/buildctl
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"]
CMD ["uvicorn", "nimbora.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--proxy-headers"]

# Worker: the runtime plus OpenTofu, the provider mirror, and Trivy (about 230 MB). The API image (the
# default target below) does not include them: the API never runs OpenTofu.
FROM runtime AS worker
USER root
COPY --from=tofu /tofu/tofu /usr/local/bin/tofu
COPY --from=tofu /mirror /opt/nimbora/tofu-mirror
COPY --from=trivy /trivy/trivy /usr/local/bin/trivy
RUN mkdir -p /app/var/infra /app/var/trivy && chown nimbora:nimbora /app/var/infra /app/var/trivy
ENV NIMBORA_TOFU_PATH=/usr/local/bin/tofu NIMBORA_TOFU_MIRROR_DIR=/opt/nimbora/tofu-mirror \
    NIMBORA_INFRA_WORK_DIR=/app/var/infra/work NIMBORA_TOFU_PLUGIN_CACHE_DIR=/app/var/infra/plugin-cache \
    NIMBORA_TRIVY_PATH=/usr/local/bin/trivy NIMBORA_TRIVY_CACHE_DIR=/app/var/trivy
USER 10001:10001
HEALTHCHECK NONE
CMD ["python", "-m", "nimbora.worker"]

# Default target: the API (and migrate, agent).
FROM runtime AS api
