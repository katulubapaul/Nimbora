"""Build and push small OCI images over the distribution API (no Docker), for tests."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from typing import Any

import httpx

OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_INDEX = "application/vnd.oci.image.index.v1+json"


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _layer(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return gzip.compress(buf.getvalue(), mtime=0)


def _push_blob(http: httpx.Client, repo: str, data: bytes) -> str:
    digest = _digest(data)
    r = http.post(f"/v2/{repo}/blobs/uploads/")
    assert r.status_code == 202, r.text
    location = r.headers["location"]
    sep = "&" if "?" in location else "?"
    r = http.put(f"{location}{sep}digest={digest}", content=data,
                 headers={"content-type": "application/octet-stream"})  # fmt: skip
    assert r.status_code == 201, r.text
    return digest


def _push_manifest(
    http: httpx.Client, repo: str, ref: str, body: dict[str, Any], media_type: str
) -> str:
    data = json.dumps(body, separators=(",", ":")).encode()
    r = http.put(f"/v2/{repo}/manifests/{ref}", content=data, headers={"content-type": media_type})
    assert r.status_code == 201, r.text
    return _digest(data)


def push_image(
    registry_url: str, auth: tuple[str, str], repo: str, tag: str, *, user: str = "10001",
    marker: str = "v1", as_index: bool = False, layer_bytes: int = 0, static: bool = False,
    extra_files: dict[str, bytes] | None = None,
) -> str:  # fmt: skip
    """Push an image; returns the digest a release would pin (the index's when ``as_index``)."""
    with httpx.Client(base_url=registry_url, auth=auth, timeout=60) as http:
        files = {"index.html": marker.encode(), "pad.bin": b"x" * layer_bytes}
        if static:  # like Nimbora's static builds: nginx serving /usr/share/nginx/html
            root = "usr/share/nginx/html/"
            files = {
                "etc/nginx/nginx.conf": b"events {}",
                root + "index.html": f"<h1>{marker}</h1>".encode(),
                root + "assets/app.js": b"console.log('" + marker.encode() + b"')",
                root + "50x.html": b"error",
            }
        files.update(extra_files or {})
        layer = _layer(files)
        config = json.dumps(
            {
                "architecture": "amd64", "os": "linux",
                "config": {"User": user, "ExposedPorts": {"8080/tcp": {}}},
                "rootfs": {"type": "layers", "diff_ids": [_digest(gzip.decompress(layer))]},
            }
        ).encode()  # fmt: skip
        layer_digest, config_digest = _push_blob(http, repo, layer), _push_blob(http, repo, config)
        manifest = {
            "schemaVersion": 2, "mediaType": OCI_MANIFEST,
            "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": config_digest, "size": len(config)},
            "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar+gzip", "digest": layer_digest, "size": len(layer)}],
        }  # fmt: skip
        if not as_index:
            return _push_manifest(http, repo, tag, manifest, OCI_MANIFEST)
        image_digest = _push_manifest(http, repo, f"{tag}-amd64", manifest, OCI_MANIFEST)
        size = len(json.dumps(manifest, separators=(",", ":")).encode())
        index = {
            "schemaVersion": 2, "mediaType": OCI_INDEX,
            "manifests": [{"mediaType": OCI_MANIFEST, "digest": image_digest, "size": size,
                           "platform": {"architecture": "amd64", "os": "linux"}}],
        }  # fmt: skip
        return _push_manifest(http, repo, tag, index, OCI_INDEX)
