#!/usr/bin/env python3
"""Stand-in for ``buildctl build`` in local tests (real BuildKit runs in CI).

It parses the same arguments, checks what the real CLI would need (context and Dockerfile present,
Docker config private), prints BuildKit-style progress, writes the metadata file with a digest, and
records each invocation as JSON next to the socket named in ``--addr``.

Marker files in the build context change behaviour: NIMBORA_TEST_FAIL (exit 1), NIMBORA_TEST_SLOW
(runs until killed), NIMBORA_TEST_NOISY (prints ~2 MiB).
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import stat
import sys
import time
from pathlib import Path


def main(argv: list[str]) -> int:
    args = {"local": {}, "opt": {}}
    it = iter(argv)
    for a in it:
        if a == "--addr":
            args["addr"] = next(it)
        elif a == "--local":
            k, v = next(it).split("=", 1)
            args["local"][k] = v
        elif a == "--opt":
            k, v = next(it).split("=", 1)
            args["opt"][k] = v
        elif a in ("--frontend", "--output", "--metadata-file"):
            args[a.strip("-")] = next(it)
        elif a.startswith("--progress"):
            args["progress"] = a.split("=", 1)[1]
    context = Path(args["local"]["context"])
    df = Path(args["local"]["dockerfile"]) / args["opt"].get("filename", "Dockerfile")
    out = dict(p.split("=", 1) for p in args["output"].split(","))
    if not context.is_dir() or not df.is_file():
        print("error: failed to solve: failed to read dockerfile", file=sys.stderr)
        return 1
    config = Path(os.environ["DOCKER_CONFIG"]) / "config.json"
    mode = stat.S_IMODE(config.stat().st_mode)
    record = {
        "argv": argv,
        "env_keys": sorted(os.environ),
        "config_mode": oct(mode),
        "config": json.loads(config.read_text()),
        "dockerfile": df.read_text(),
        "dockerignore": (context / ".dockerignore").read_text()
        if (context / ".dockerignore").exists()
        else None,
        "files": sorted(str(p.relative_to(context)) for p in context.rglob("*") if p.is_file()),
        "executables": sorted(
            str(p.relative_to(context))
            for p in context.rglob("*")
            if p.is_file() and os.access(p, os.X_OK)
        ),
        "output": out,
    }
    record_dir = Path(args["addr"].removeprefix("unix://")).parent
    (record_dir / f"buildctl-{time.time_ns()}.json").write_text(json.dumps(record))

    print("#1 [internal] load build definition from Dockerfile", flush=True)
    for i, line in enumerate(df.read_text().splitlines(), start=2):
        print(f"#{i} {line}", flush=True)
    if (context / "NIMBORA_TEST_FAIL").exists():
        print(
            'ERROR: process "/bin/sh -c npm ci" did not complete successfully: exit code: 1',
            flush=True,
        )
        return 1
    if (context / "NIMBORA_TEST_SLOW").exists():
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        while True:
            print("#9 ... still working", flush=True)
            time.sleep(0.2)
    if (context / "NIMBORA_TEST_NOISY").exists():
        for _ in range(2048):
            print("x" * 1023, flush=True)
    digest = (
        "sha256:"
        + hashlib.sha256(df.read_bytes() + json.dumps(record["files"]).encode()).hexdigest()
    )
    print(f"#99 pushing {out['name']} with digest {digest}", flush=True)
    Path(args["metadata-file"]).write_text(json.dumps({"containerimage.digest": digest}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
