"""Deterministic application detectors.

Each detector reads a few manifest files from a SourceTree and never executes anything.
``detect`` merges the findings into one AppSpec.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from nimbora.modules.detection.spec import AppSpec, Evidence
from nimbora.modules.sources.archive import SourceTree

DETECTOR_VERSION = "2027.01.1"

_ENV_FILES = (".env.example", ".env.sample", ".env.template", ".env.dist")
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Z_][A-Z0-9_]{0,127})\s*=")
_REQ_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass
class Finding:
    """Partial result from one detector."""

    runtime: str | None = None
    framework: str | None = None
    runtime_version: str | None = None
    package_manager: str | None = None
    install_command: str | None = None
    build_command: str | None = None
    start_command: str | None = None
    output_directory: str | None = None
    port: int | None = None
    dockerfile: str | None = None
    services: set[str] = field(default_factory=set)
    evidence: list[Evidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def note(self, file: str, reason: str) -> None:
        self.evidence.append(Evidence(file=file, reason=reason))


# --- helpers --------------------------------------------------------------------------------


def _json(tree: SourceTree, path: str) -> dict[str, Any] | None:
    text = tree.read_text(path)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _toml(tree: SourceTree, path: str) -> dict[str, Any] | None:
    text = tree.read_text(path)
    if text is None:
        return None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def _first_line(tree: SourceTree, path: str) -> str | None:
    text = tree.read_text(path, 1024)
    if not text:
        return None
    line = text.strip().splitlines()[0].strip() if text.strip() else ""
    return line[:50] or None


# --- Dockerfile -----------------------------------------------------------------------------


def detect_dockerfile(tree: SourceTree) -> Finding | None:
    if not tree.exists("Dockerfile"):
        return None
    f = Finding(runtime="docker", dockerfile="Dockerfile")
    f.note("Dockerfile", "A Dockerfile defines how to build and run the app.")
    text = tree.read_text("Dockerfile") or ""
    for line in text.splitlines():
        match = re.match(r"^\s*EXPOSE\s+(\d{1,5})", line, re.IGNORECASE)
        if match and 0 < int(match.group(1)) < 65536:
            f.port = int(match.group(1))
            f.note("Dockerfile", f"EXPOSE {f.port}")
            break
    return f


# --- Node.js --------------------------------------------------------------------------------

_NODE_SERVICES = {
    "pg": "postgres",
    "postgres": "postgres",
    "@neondatabase/serverless": "postgres",
    "mysql": "mysql",
    "mysql2": "mysql",
    "mongodb": "mongodb",
    "mongoose": "mongodb",
    "redis": "redis",
    "ioredis": "redis",
    "bullmq": "redis",
}
_NODE_SERVERS = {"express": "express", "fastify": "fastify", "koa": "koa", "hono": "hono"}


def _node_package_manager(tree: SourceTree, pkg: dict[str, Any]) -> tuple[str, str | None]:
    for lock, pm in (
        ("pnpm-lock.yaml", "pnpm"),
        ("yarn.lock", "yarn"),
        ("bun.lock", "bun"),
        ("bun.lockb", "bun"),
        ("package-lock.json", "npm"),
    ):
        if tree.exists(lock):
            return pm, lock
    declared = str(pkg.get("packageManager", ""))
    for pm in ("pnpm", "yarn", "bun", "npm"):
        if declared.startswith(pm + "@"):
            return pm, None
    return "npm", None


def _node_install(tree: SourceTree, pm: str, lock: str | None) -> str:
    if pm == "pnpm":
        return "pnpm install --frozen-lockfile" if lock else "pnpm install"
    if pm == "yarn":
        if tree.exists(".yarnrc.yml"):
            return "yarn install --immutable"
        return "yarn install --frozen-lockfile" if lock else "yarn install"
    if pm == "bun":
        return "bun install --frozen-lockfile" if lock else "bun install"
    return "npm ci" if lock else "npm install"


def detect_node(tree: SourceTree) -> Finding | None:
    pkg = _json(tree, "package.json")
    if pkg is None:
        return None
    f = Finding(runtime="node")
    f.note("package.json", "Node.js package manifest.")
    deps: dict[str, Any] = {}
    for key in ("dependencies", "devDependencies"):
        section = pkg.get(key)
        if isinstance(section, dict):
            deps.update(section)
    raw_scripts = pkg.get("scripts")
    scripts: dict[str, Any] = raw_scripts if isinstance(raw_scripts, dict) else {}

    pm, lock = _node_package_manager(tree, pkg)
    f.package_manager = pm
    if lock:
        f.note(lock, f"Lockfile for {pm}.")
    f.install_command = _node_install(tree, pm, lock)

    def run(script: str) -> str:
        return f"{pm} run {script}"

    engines = pkg.get("engines")
    if isinstance(engines, dict) and isinstance(engines.get("node"), str):
        f.runtime_version = str(engines["node"])[:50]
        f.note("package.json", f"engines.node = {f.runtime_version}")
    else:
        for file in (".nvmrc", ".node-version"):
            version = _first_line(tree, file)
            if version:
                f.runtime_version = version
                f.note(file, f"Node.js version {version}")
                break

    if "build" in scripts:
        f.build_command = run("build")

    if "next" in deps:
        f.framework = "nextjs"
        f.port = 3000
        f.start_command = run("start") if "start" in scripts else "npx next start"
        f.build_command = f.build_command or "npx next build"
        f.note("package.json", "Depends on next (Next.js).")
    elif "@nestjs/core" in deps:
        f.framework = "nestjs"
        f.port = 3000
        f.start_command = run("start:prod") if "start:prod" in scripts else run("start")
        f.note("package.json", "Depends on @nestjs/core (NestJS).")
    elif server := next((name for dep, name in _NODE_SERVERS.items() if dep in deps), None):
        f.framework = server
        f.port = 3000
        if "start" in scripts:
            f.start_command = run("start")
        elif isinstance(pkg.get("main"), str) and re.fullmatch(
            r"[A-Za-z0-9._/-]{1,200}", pkg["main"]
        ):
            f.start_command = f"node {pkg['main']}"
        f.note("package.json", f"Depends on {server}.")
    elif "vite" in deps:
        f.framework = "vite"
        f.output_directory = "dist"
        f.note("package.json", "Depends on vite: a static build served from dist/.")
    elif "react-scripts" in deps:
        f.framework = "create-react-app"
        f.output_directory = "build"
        f.note("package.json", "Depends on react-scripts: a static build served from build/.")
    elif "start" in scripts:
        f.start_command = run("start")
        f.port = 3000
        f.note("package.json", "Has a start script.")

    for dep, service in _NODE_SERVICES.items():
        if dep in deps:
            f.services.add(service)
            f.note("package.json", f"Depends on {dep} ({service}).")
    if "@prisma/client" in deps or "prisma" in deps:
        schema = tree.read_text("prisma/schema.prisma") or ""
        match = re.search(r'provider\s*=\s*"(postgresql|mysql|mongodb)"', schema)
        if match:
            service = {"postgresql": "postgres"}.get(match.group(1), match.group(1))
            f.services.add(service)
            f.note("prisma/schema.prisma", f"Prisma datasource uses {match.group(1)}.")

    if pkg.get("workspaces") or tree.exists("pnpm-workspace.yaml") or tree.exists("turbo.json"):
        f.warnings.append(
            "This looks like a monorepo. Set the source's root directory to the app "
            "you want to deploy."
        )
    return f


# --- Python ---------------------------------------------------------------------------------

_PY_SERVICES = {
    "psycopg": "postgres",
    "psycopg2": "postgres",
    "psycopg2-binary": "postgres",
    "psycopg-binary": "postgres",
    "asyncpg": "postgres",
    "redis": "redis",
    "celery": "redis",
    "rq": "redis",
    "mysqlclient": "mysql",
    "pymysql": "mysql",
    "pymongo": "mongodb",
    "motor": "mongodb",
}


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _python_dependencies(tree: SourceTree, f: Finding) -> set[str]:
    names: set[str] = set()
    pyproject = _toml(tree, "pyproject.toml")
    if pyproject:
        project = pyproject.get("project") or {}
        for dep in project.get("dependencies") or []:
            if isinstance(dep, str) and (m := _REQ_NAME.match(dep)):
                names.add(_normalize(m.group(1)))
        poetry = ((pyproject.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
        names |= {_normalize(n) for n in poetry if n.lower() != "python"}
        f.note("pyproject.toml", "Python project manifest.")
    for req in ("requirements.txt", "requirements/base.txt", "requirements/prod.txt"):
        text = tree.read_text(req)
        if text is None:
            continue
        f.note(req, "Python requirements file.")
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if line and not line.startswith("-") and (m := _REQ_NAME.match(line)):
                names.add(_normalize(m.group(1)))
    return names


def _python_version(tree: SourceTree, f: Finding) -> None:
    version = _first_line(tree, ".python-version")
    if version:
        f.runtime_version = version
        f.note(".python-version", f"Python {version}")
        return
    runtime = _first_line(tree, "runtime.txt")
    if runtime and runtime.startswith("python-"):
        f.runtime_version = runtime.removeprefix("python-")
        f.note("runtime.txt", runtime)
        return
    pyproject = _toml(tree, "pyproject.toml") or {}
    requires = (pyproject.get("project") or {}).get("requires-python")
    if isinstance(requires, str):
        f.runtime_version = requires[:50]
        f.note("pyproject.toml", f"requires-python = {requires}")


def _find_module(tree: SourceTree, marker: str, candidates: tuple[str, ...]) -> str | None:
    """First candidate file that contains ``marker``, as a dotted module path."""
    for path in candidates:
        text = tree.read_text(path)
        if text and marker in text:
            return path.removesuffix(".py").replace("/", ".")
    return None


_PY_APP_FILES = (
    "main.py",
    "app.py",
    "app/main.py",
    "src/main.py",
    "api/main.py",
    "server.py",
    "wsgi.py",
)


def detect_python(tree: SourceTree) -> Finding | None:
    markers = ("pyproject.toml", "requirements.txt", "Pipfile", "manage.py", "setup.py")
    if not any(tree.exists(m) for m in markers):
        return None
    f = Finding(runtime="python")
    deps = _python_dependencies(tree, f)
    pyproject = _toml(tree, "pyproject.toml") or {}

    if tree.exists("uv.lock"):
        f.package_manager = "uv"
        f.install_command = "uv sync --frozen --no-dev"
        f.note("uv.lock", "Lockfile for uv.")
    elif tree.exists("poetry.lock") or (pyproject.get("tool") or {}).get("poetry"):
        f.package_manager = "poetry"
        f.install_command = "poetry install --only main --no-root"
        f.note("poetry.lock" if tree.exists("poetry.lock") else "pyproject.toml", "Uses Poetry.")
    else:
        f.package_manager = "pip"
        f.install_command = (
            "pip install -r requirements.txt"
            if tree.exists("requirements.txt")
            else "pip install ."
        )
    prefix = {"uv": "uv run ", "poetry": "poetry run "}.get(f.package_manager, "")
    _python_version(tree, f)

    if "django" in deps or tree.exists("manage.py"):
        f.framework = "django"
        f.port = 8000
        wsgi = next((p for p in tree.paths if p.endswith("/wsgi.py") and p.count("/") == 1), None)
        if wsgi:
            wsgi_module = wsgi.removesuffix(".py").replace("/", ".")
            f.start_command = f"{prefix}gunicorn {wsgi_module}:application --bind 0.0.0.0:8000"
            f.note(wsgi, "Django WSGI entry point.")
        f.build_command = f"{prefix}python manage.py collectstatic --noinput"
        f.note("manage.py" if tree.exists("manage.py") else "requirements", "Django project.")
        if "gunicorn" not in deps:
            f.warnings.append("Add gunicorn to your dependencies to serve Django in production.")
    elif "fastapi" in deps:
        f.framework = "fastapi"
        f.port = 8000
        module = _find_module(tree, "FastAPI(", _PY_APP_FILES)
        if module:
            f.start_command = f"{prefix}uvicorn {module}:app --host 0.0.0.0 --port 8000"
            f.note(module.replace(".", "/") + ".py", "Creates the FastAPI app.")
        else:
            f.warnings.append(
                "Could not find where the FastAPI app is created; set the start command."
            )
    elif "flask" in deps:
        f.framework = "flask"
        f.port = 8000
        module = _find_module(tree, "Flask(", _PY_APP_FILES)
        if module:
            f.start_command = f"{prefix}gunicorn {module}:app --bind 0.0.0.0:8000"
            f.note(module.replace(".", "/") + ".py", "Creates the Flask app.")
        if "gunicorn" not in deps:
            f.warnings.append("Add gunicorn to your dependencies to serve Flask in production.")

    for dep, service in _PY_SERVICES.items():
        if dep in deps:
            f.services.add(service)
            f.note("dependencies", f"Depends on {dep} ({service}).")
    if f.framework == "django" and not f.services & {"postgres", "mysql"}:
        f.warnings.append("Django defaults to SQLite, which does not persist across deployments.")
    return f


# --- Go -------------------------------------------------------------------------------------


def detect_go(tree: SourceTree) -> Finding | None:
    text = tree.read_text("go.mod")
    if text is None:
        return None
    f = Finding(runtime="go", package_manager="go modules")
    f.note("go.mod", "Go module.")
    if m := re.search(r"^go\s+(\d+\.\d+(?:\.\d+)?)", text, re.MULTILINE):
        f.runtime_version = m.group(1)
    for module, name in (
        ("github.com/gin-gonic/gin", "gin"),
        ("github.com/labstack/echo", "echo"),
        ("github.com/gofiber/fiber", "fiber"),
        ("github.com/go-chi/chi", "chi"),
    ):
        if module in text:
            f.framework = name
            f.note("go.mod", f"Requires {module}.")
            break
    f.install_command = "go mod download"
    f.build_command = "go build -o /app/server ."
    f.start_command = "/app/server"
    f.port = 8080
    for module, service in (
        ("github.com/jackc/pgx", "postgres"),
        ("github.com/lib/pq", "postgres"),
        ("github.com/redis/go-redis", "redis"),
        ("github.com/go-sql-driver/mysql", "mysql"),
        ("go.mongodb.org/mongo-driver", "mongodb"),
    ):
        if module in text:
            f.services.add(service)
    return f


# --- static sites ---------------------------------------------------------------------------


def detect_static(tree: SourceTree) -> Finding | None:
    for path in ("index.html", "public/index.html"):
        if tree.exists(path):
            f = Finding(
                runtime="static", output_directory=path.rsplit("/", 1)[0] if "/" in path else "."
            )
            f.note(path, "Static HTML site.")
            return f
    return None


# --- environment variables ------------------------------------------------------------------


def env_var_names(tree: SourceTree) -> tuple[list[str], list[Evidence], list[str]]:
    names: list[str] = []
    evidence: list[Evidence] = []
    warnings: list[str] = []
    for file in _ENV_FILES:
        text = tree.read_text(file)
        if text is None:
            continue
        found = [m.group(1) for line in text.splitlines() if (m := _ENV_LINE.match(line))]
        names += [n for n in found if n not in names]
        evidence.append(
            Evidence(file=file, reason=f"Lists {len(found)} environment variable names.")
        )
    if tree.exists(".env"):
        # Deliberately not read: it may contain real secrets.
        warnings.append(
            "The source contains a .env file. It may hold secrets; remove it from the repository "
            "and rotate anything it contains. Nimbora did not read it."
        )
    return names[:200], evidence, warnings


# --- merge ----------------------------------------------------------------------------------


def detect(tree: SourceTree, root_directory: str = "") -> AppSpec:
    docker = detect_dockerfile(tree)
    language = detect_node(tree) or detect_python(tree) or detect_go(tree)
    static = None if language else detect_static(tree)
    findings = [f for f in (docker, language, static) if f is not None]

    spec = AppSpec(root_directory=root_directory)
    if not findings:
        spec.warnings.append(
            "Could not recognize the application. Add a Dockerfile, or set the runtime "
            "and commands manually."
        )
        return spec

    primary = findings[0]
    secondary = language if docker else None

    spec.runtime = primary.runtime  # type: ignore[assignment]
    spec.dockerfile = primary.dockerfile
    for name in ("framework", "runtime_version", "package_manager", "output_directory", "port"):
        value = getattr(primary, name) or (getattr(secondary, name) if secondary else None)
        setattr(spec, name, value)
    if not docker:
        spec.install_command = primary.install_command
        spec.build_command = primary.build_command
        spec.start_command = primary.start_command

    services: set[str] = set()
    for f in findings:
        services |= f.services
        spec.evidence += f.evidence
        spec.warnings += [w for w in f.warnings if w not in spec.warnings]
    spec.services = sorted(services)  # type: ignore[arg-type]

    env, env_evidence, env_warnings = env_var_names(tree)
    spec.env_vars = env
    spec.evidence += env_evidence
    spec.warnings += env_warnings

    if (
        docker
        or spec.runtime == "static"
        or (spec.framework and (spec.start_command or spec.output_directory))
    ):
        spec.confidence = "high"
    elif spec.framework or spec.start_command:
        spec.confidence = "medium"
    else:
        spec.confidence = "low"
        spec.warnings.append("No start command was found; set one before building.")
    return _validated(spec)


def _validated(spec: AppSpec) -> AppSpec:
    """Validate the merged spec; drop any value from the repository that fails validation."""
    data = spec.model_dump()
    for _ in range(len(data)):
        try:
            return AppSpec.model_validate(data)
        except ValidationError as exc:
            for error in exc.errors():
                field_name = str(error["loc"][0])
                data[field_name] = [] if isinstance(data.get(field_name), list) else None
                data["warnings"].append(f"Ignored an unusable value for '{field_name}'.")
    return AppSpec(root_directory=spec.root_directory, warnings=data["warnings"])
