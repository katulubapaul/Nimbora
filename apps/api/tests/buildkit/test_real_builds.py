"""Real builds with BuildKit, then run the images. Needs a BuildKit daemon, a registry, and Docker.

Enabled by NIMBORA_TEST_BUILDKIT_ADDR (CI job `builds-e2e`). Uses Nimbora's own detection,
Dockerfile generation, context preparation, and buildctl runner, exactly as the worker does.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from nimbora.core.config import Settings
from nimbora.modules.builds.activities import prepare_context
from nimbora.modules.builds.buildkit import run_build
from nimbora.modules.detection.detectors import detect
from nimbora.modules.detection.spec import AppSpecFields
from nimbora.modules.sources.archive import open_archive
from tests.helpers.archives import Files, targz

ADDR = os.environ.get("NIMBORA_TEST_BUILDKIT_ADDR")
REGISTRY_PUSH = os.environ.get("NIMBORA_TEST_REGISTRY", "registry:5000")  # as BuildKit sees it
REGISTRY_PULL = os.environ.get("NIMBORA_TEST_REGISTRY_PULL", "127.0.0.1:5000")  # as Docker sees it

pytestmark = [
    pytest.mark.skipif(
        not ADDR or not shutil.which("docker"), reason="needs BuildKit, a registry, and Docker"
    ),
    pytest.mark.buildkit,
]

APPS: dict[str, tuple[Files, dict[str, object]]] = {
    "node-express": (
        {
            "package.json": json.dumps(
                {"name": "x", "main": "server.js", "dependencies": {"express": "^5.1.0"}}
            ),
            "server.js": "const app=require('express')();app.get('/',(q,r)=>r.send('ok-node'));app.listen(process.env.PORT||3000,'0.0.0.0');\n",
        },
        {},
    ),
    "node-static-build": (
        {
            "package.json": json.dumps(
                {
                    "name": "x",
                    "scripts": {"build": "mkdir -p dist && echo ok-node-static > dist/index.html"},
                }
            )
        },
        {"output_directory": "dist", "start_command": None},
    ),
    "python-fastapi": (
        {
            "requirements.txt": "fastapi\nuvicorn\n",
            "main.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/')\ndef root():\n    return 'ok-python'\n",
            ".env": "SECRET=must-not-be-in-image\n",
        },
        {},
    ),
    "go-stdlib": (
        {
            "go.mod": "module example.com/app\n\ngo 1.25\n",
            "main.go": 'package main\nimport ("net/http";"os")\nfunc main(){http.HandleFunc("/",func(w http.ResponseWriter,_ *http.Request){w.Write([]byte("ok-go"))});p:=os.Getenv("PORT");if p==""{p="8080"};http.ListenAndServe(":"+p,nil)}\n',
        },
        {},
    ),
    "static": ({"index.html": "ok-static\n"}, {}),
    "dockerfile": (
        {
            "Dockerfile": 'FROM busybox:1.37\nRUN adduser -D -u 1234 web && mkdir /www && echo ok-docker > /www/index.html\nUSER web\nEXPOSE 8000\nCMD ["httpd","-f","-p","8000","-h","/www"]\n',
        },
        {},
    ),
}


def settings() -> Settings:
    return Settings(
        _env_file=None,
        buildkit_addr=ADDR,
        buildctl_path=os.environ.get("NIMBORA_TEST_BUILDCTL", "buildctl"),
        registry=REGISTRY_PUSH,
        registry_insecure=True,
        registry_username=os.environ.get("NIMBORA_TEST_REGISTRY_USER"),
        registry_password=os.environ.get("NIMBORA_TEST_REGISTRY_PASSWORD"),
    )  # type: ignore[call-arg]


def docker(*args: str) -> str:
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True, timeout=300
    ).stdout.strip()


def fetch(url: str, deadline: float) -> str:
    while True:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:  # noqa: S310 - local test URL
                return str(response.read().decode())
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(1)


@pytest.mark.parametrize("name", list(APPS))
async def test_build_and_run(name: str, tmp_path: Path) -> None:
    files, overrides = APPS[name]
    archive = tmp_path / "src.tar.gz"
    archive.write_bytes(targz(files))
    with open_archive(archive) as tree:
        detected = detect(tree)
    fields = {k: v for k, v in detected.model_dump().items() if k in AppSpecFields.model_fields}
    fields.update(overrides)
    spec = AppSpecFields.model_validate(fields)

    work = tmp_path / "work"
    work.mkdir()
    context, df_dir, df_name = prepare_context(archive, "", spec, work, 100 * 1024 * 1024)
    image = f"{REGISTRY_PUSH}/nimbora/test/{name}:{int(time.time())}"
    result = await run_build(
        settings(), context_dir=context, dockerfile_dir=df_dir, dockerfile_name=df_name,
        image=image, log_path=tmp_path / "build.log", heartbeat=lambda: None,
    )  # fmt: skip
    print((tmp_path / "build.log").read_text()[-3000:])

    pull_ref = (
        image.replace(REGISTRY_PUSH, REGISTRY_PULL, 1).rsplit(":", 1)[0] + "@" + result.digest
    )
    docker("pull", pull_ref)
    user = docker("image", "inspect", "--format", "{{.Config.User}}", pull_ref)
    assert user not in ("", "0", "root", "0:0"), f"{name} runs as root"

    port = (
        {"static": 8080, "node-static-build": 8080, "dockerfile": 8000}.get(name)
        or spec.port
        or 8080
    )
    container = docker("run", "-d", "-p", f"127.0.0.1::{port}", pull_ref)
    try:
        host_port = docker("port", container, str(port)).splitlines()[0].rsplit(":", 1)[1]
        body = await asyncio.to_thread(fetch, f"http://127.0.0.1:{host_port}/", time.time() + 90)
        expected = {
            "node-express": "ok-node", "node-static-build": "ok-node-static", "python-fastapi": "ok-python",
            "go-stdlib": "ok-go", "static": "ok-static", "dockerfile": "ok-docker",
        }[name]  # fmt: skip
        assert expected in body
        if name == "python-fastapi":
            leaked = subprocess.run(
                ["docker", "exec", container, "cat", "/app/.env"], capture_output=True, check=False
            )
            assert leaked.returncode != 0, ".env was copied into the image"
    finally:
        logs = subprocess.run(
            ["docker", "logs", container], capture_output=True, text=True, check=False
        )
        print(logs.stdout[-2000:], logs.stderr[-2000:])
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
