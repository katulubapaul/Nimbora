"""Publish a static release to S3 + CloudFront. Synchronous; run in a worker thread.

Static builds are nginx images that serve /usr/share/nginx/html (Phase 3b). The worker reads
the release image's layers from Nimbora's registry (digests checked), takes the files under that
directory (applying whiteouts, later layers win), and uploads them to ``releases/v<N>/``. The
distribution's origin path then moves to that prefix, so a rollback is only a pointer change.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import mimetypes
import posixpath
import tarfile
import zlib
from collections.abc import Callable
from typing import Any

import httpx
from botocore.exceptions import BotoCoreError, ClientError

from nimbora.core.config import Settings
from nimbora.modules.deployments.aws_images import (
    INDEX_TYPES,
    MANIFEST_TYPES,
    ImageCopyError,
    _Registry,
)

WEB_ROOT = "usr/share/nginx/html/"
MARKER = ".nimbora-release.json"
_MAX_FILES = 20_000


class SitePublishError(Exception):
    """Messages are safe to show."""


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _manifest_for_amd64(registry: _Registry, digest: str) -> dict[str, Any]:
    data, media_type = registry.manifest(digest)
    if media_type in INDEX_TYPES:
        for child in json.loads(data).get("manifests", []):
            platform = child.get("platform") or {}
            if platform.get("os") == "linux" and platform.get("architecture") == "amd64":
                return _manifest_for_amd64(registry, child["digest"])
        raise SitePublishError("The release image has no linux/amd64 variant.")
    if media_type not in MANIFEST_TYPES:
        raise SitePublishError(f"Unsupported image manifest type {media_type!r}.")
    manifest: dict[str, Any] = json.loads(data)
    return manifest


def _layer_tar(blob: bytes) -> tarfile.TarFile:
    if blob[:2] == b"\x1f\x8b":
        blob = gzip.decompress(blob)
    elif blob[:4] == b"\x28\xb5\x2f\xfd":
        raise SitePublishError("zstd-compressed image layers are not supported yet.")
    return tarfile.open(fileobj=io.BytesIO(blob), mode="r:")


def static_files(settings: Settings, registry: _Registry, digest: str) -> dict[str, bytes]:
    """The image's files under /usr/share/nginx/html, as relative path -> content."""
    manifest = _manifest_for_amd64(registry, digest)
    files: dict[str, bytes] = {}
    total = 0
    for layer in manifest.get("layers", []):
        blob = registry.blob(layer["digest"])
        total += len(blob)
        if total > settings.image_copy_max_bytes:
            raise SitePublishError("The image is larger than this instance allows.")
        try:
            tar = _layer_tar(blob)
        except (OSError, tarfile.TarError, zlib.error, EOFError) as exc:
            raise SitePublishError("A layer of the release image could not be read.") from exc
        with tar:
            for member in tar.getmembers():
                name = posixpath.normpath(member.name.lstrip("./").lstrip("/"))
                if not name.startswith(WEB_ROOT.rstrip("/")):
                    continue
                rel = name[len(WEB_ROOT) :] if name.startswith(WEB_ROOT) else ""
                base = posixpath.basename(rel)
                if base == ".wh..wh..opq":  # opaque directory: drop what lower layers had
                    prefix = posixpath.dirname(rel)
                    keep = prefix + "/" if prefix else ""
                    files = {k: v for k, v in files.items() if keep and not k.startswith(keep)}
                    continue
                if base.startswith(".wh."):
                    gone = posixpath.join(posixpath.dirname(rel), base[4:])
                    files = {
                        k: v for k, v in files.items() if k != gone and not k.startswith(gone + "/")
                    }
                    continue
                if not member.isfile() or not rel or rel.startswith("..") or "/../" in f"/{rel}/":
                    continue
                handle = tar.extractfile(member)
                if handle is not None:
                    files[rel] = handle.read()
                if len(files) > _MAX_FILES:
                    raise SitePublishError("The site has more files than this instance allows.")
    if "index.html" not in files:
        raise SitePublishError(
            "This release has no static site (no index.html in /usr/share/nginx/html). Builds of "
            "apps with a server run on ECS instead."
        )
    return files


def _content_type(path: str) -> str:
    guessed = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return f"{guessed}; charset=utf-8" if guessed.startswith("text/") or guessed in (
        "application/javascript", "application/json",
    ) else guessed  # fmt: skip


def publish(
    settings: Settings, s3: Any, *, image_ref: str, digest: str, bucket: str, version: int,
    progress: Callable[[], None],
) -> int:  # fmt: skip
    """Upload the release's files once (skipped if already there). Returns files uploaded."""
    host, _, rest = image_ref.partition("/")
    if host != settings.registry or not rest:
        raise SitePublishError("Releases must come from Nimbora's own registry.")
    prefix = f"releases/v{version}/"
    try:
        marker = json.loads(s3.get_object(Bucket=bucket, Key=prefix + MARKER)["Body"].read())
        if marker.get("digest") == digest:
            return 0  # this release is already published (rollback, retry)
    except ClientError as exc:
        if _code(exc) not in ("NoSuchKey", "404", "AccessDenied"):
            raise SitePublishError(f"S3 refused the request ({_code(exc) or 'error'}).") from exc
    source_repo = rest.rsplit(":", 1)[0] if ":" in rest.rsplit("/", 1)[-1] else rest
    registry = _Registry(settings, source_repo)
    try:
        files = static_files(settings, registry, digest)
    except (ImageCopyError, httpx.HTTPError) as exc:
        raise SitePublishError(str(exc) or "Nimbora could not read the release.") from exc
    finally:
        registry.close()
    try:
        for path, content in sorted(files.items()):
            s3.put_object(
                Bucket=bucket, Key=prefix + path, Body=content, ContentType=_content_type(path),
                CacheControl="public, max-age=300",
                ChecksumSHA256=base64.b64encode(hashlib.sha256(content).digest()).decode(),
            )  # fmt: skip
            progress()
        s3.put_object(
            Bucket=bucket, Key=prefix + MARKER, Body=json.dumps({"digest": digest}).encode(),
            ContentType="application/json", CacheControl="no-store",
        )  # fmt: skip
    except ClientError as exc:
        raise SitePublishError(f"S3 refused the upload ({_code(exc) or 'error'}).") from exc
    except BotoCoreError as exc:
        raise SitePublishError("Nimbora could not reach S3. Try again.") from exc
    return len(files)


def point_distribution(
    cloudfront: Any, *, distribution_id: str, version: int, reference: str
) -> None:
    """Serve ``releases/v<version>/`` and invalidate everything cached."""
    try:
        got = cloudfront.get_distribution_config(Id=distribution_id)
        config = got["DistributionConfig"]
        origins = config["Origins"]["Items"]
        if len(origins) != 1:
            raise SitePublishError("The site's distribution has an unexpected origin setup.")
        origins[0]["OriginPath"] = f"/releases/v{version}"
        cloudfront.update_distribution(
            Id=distribution_id, IfMatch=got["ETag"], DistributionConfig=config
        )
        cloudfront.create_invalidation(
            DistributionId=distribution_id,
            InvalidationBatch={
                "Paths": {"Quantity": 1, "Items": ["/*"]},
                "CallerReference": reference,
            },
        )
    except ClientError as exc:
        raise SitePublishError(f"CloudFront refused the update ({_code(exc) or 'error'}).") from exc
    except BotoCoreError as exc:
        raise SitePublishError("Nimbora could not reach CloudFront. Try again.") from exc


def deployed(cloudfront: Any, *, distribution_id: str, version: int) -> bool:
    try:
        d = cloudfront.get_distribution(Id=distribution_id)["Distribution"]
    except (ClientError, BotoCoreError):
        return False
    path = d["DistributionConfig"]["Origins"]["Items"][0].get("OriginPath")
    return bool(d.get("Status") == "Deployed" and path == f"/releases/v{version}")
