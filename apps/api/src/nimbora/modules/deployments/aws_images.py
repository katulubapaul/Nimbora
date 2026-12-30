"""Copy a release image from Nimbora's registry into the environment's ECR repository.

Synchronous (httpx and boto3); run in a worker thread. No Docker daemon: manifests and blobs
move through the OCI distribution API on one side and the ECR layer upload API on the other.
Every manifest and blob is checked against its digest, so ECR receives exactly the release.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

import httpx
from botocore.exceptions import BotoCoreError, ClientError

from nimbora.core.config import Settings

INDEX_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
)
MANIFEST_TYPES = (
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
_ACCEPT = ", ".join((*INDEX_TYPES, *MANIFEST_TYPES))
_MAX_MANIFEST = 4 * 1024 * 1024


class ImageCopyError(Exception):
    """Messages are safe to show."""


@dataclass(frozen=True, slots=True)
class CopiedImage:
    user: str  # the image's configured user (linux/amd64), checked by the caller
    bytes_uploaded: int


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


class _Registry:
    def __init__(self, settings: Settings, repository: str) -> None:
        scheme = "http" if settings.registry_insecure else "https"
        auth = None
        if settings.registry_username and settings.registry_password:
            auth = (settings.registry_username, settings.registry_password.get_secret_value())
        self.repo = repository
        self.http = httpx.Client(
            base_url=f"{scheme}://{settings.registry}",
            auth=auth,
            timeout=httpx.Timeout(60.0, connect=10.0),
            follow_redirects=True,
        )

    def manifest(self, digest: str) -> tuple[bytes, str]:
        r = self.http.get(f"/v2/{self.repo}/manifests/{digest}", headers={"accept": _ACCEPT})
        if r.status_code != 200:
            raise ImageCopyError(
                f"Nimbora's registry has no manifest {digest[:19]}… for this release."
            )
        data = r.content
        if len(data) > _MAX_MANIFEST or _sha256(data) != digest:
            raise ImageCopyError("A manifest from Nimbora's registry did not match its digest.")
        media_type = r.headers.get("content-type", "").split(";")[0] or json.loads(data).get(
            "mediaType", ""
        )
        return data, media_type

    def blob(self, digest: str) -> bytes:
        r = self.http.get(f"/v2/{self.repo}/blobs/{digest}")
        if r.status_code != 200 or _sha256(r.content) != digest:
            raise ImageCopyError("A blob from Nimbora's registry did not match its digest.")
        return r.content

    def stream_blob(self, digest: str) -> AbstractContextManager[httpx.Response]:
        return self.http.stream("GET", f"/v2/{self.repo}/blobs/{digest}")

    def close(self) -> None:
        self.http.close()


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


class _Copier:
    def __init__(
        self, settings: Settings, registry: _Registry, ecr: Any, repository: str,
        progress: Callable[[], None],
    ) -> None:  # fmt: skip
        self.settings, self.src, self.ecr, self.repo = settings, registry, ecr, repository
        self.progress = progress
        self.uploaded = 0

    def _available(self, digest: str) -> bool:
        layers = self.ecr.batch_check_layer_availability(
            repositoryName=self.repo, layerDigests=[digest]
        ).get("layers", [])
        return any(x.get("layerAvailability") == "AVAILABLE" for x in layers)

    def blob(self, digest: str) -> None:
        if self._available(digest):
            return
        upload = self.ecr.initiate_layer_upload(repositoryName=self.repo)
        upload_id, part = upload["uploadId"], int(upload.get("partSize") or 10 * 1024 * 1024)
        hasher, offset = hashlib.sha256(), 0
        with self.src.stream_blob(digest) as r:
            if r.status_code != 200:
                raise ImageCopyError("Nimbora's registry is missing a layer of this release.")
            buf = bytearray()

            def flush(chunk: bytes) -> None:
                nonlocal offset
                self.ecr.upload_layer_part(
                    repositoryName=self.repo, uploadId=upload_id, partFirstByte=offset,
                    partLastByte=offset + len(chunk) - 1, layerPartBlob=chunk,
                )  # fmt: skip
                offset += len(chunk)
                self.progress()

            for data in r.iter_bytes(1024 * 1024):
                hasher.update(data)
                buf.extend(data)
                self.uploaded += len(data)
                if self.uploaded > self.settings.image_copy_max_bytes:
                    raise ImageCopyError("The image is larger than this instance allows.")
                while len(buf) >= part:
                    flush(bytes(buf[:part]))
                    del buf[:part]
            if buf or offset == 0:
                flush(bytes(buf))
        if "sha256:" + hasher.hexdigest() != digest:
            raise ImageCopyError("A layer from Nimbora's registry did not match its digest.")
        self.ecr.complete_layer_upload(
            repositoryName=self.repo, uploadId=upload_id, layerDigests=[digest]
        )

    def put(self, manifest: bytes, media_type: str, digest: str, tag: str | None) -> None:
        kwargs: dict[str, Any] = {
            "repositoryName": self.repo,
            "imageManifest": manifest.decode(),
            "imageManifestMediaType": media_type,
            "imageDigest": digest,
        }
        if tag:
            kwargs["imageTag"] = tag
        try:
            self.ecr.put_image(**kwargs)
        except ClientError as exc:
            if _code(exc) not in ("ImageAlreadyExistsException",):
                raise

    def image(self, digest: str) -> str:
        """Copy one single-platform manifest with its blobs. Returns the configured user."""
        data, media_type = self.src.manifest(digest)
        if media_type not in MANIFEST_TYPES:
            raise ImageCopyError(f"Unsupported image manifest type {media_type!r}.")
        manifest = json.loads(data)
        config_digest = manifest["config"]["digest"]
        user = str((json.loads(self.src.blob(config_digest)).get("config") or {}).get("User") or "")
        for blob in [manifest["config"], *manifest.get("layers", [])]:
            self.blob(blob["digest"])
        self.put(data, media_type, digest, None)
        return user


def copy_release_image(
    settings: Settings, ecr: Any, *, image_ref: str, digest: str, repository: str, tag: str,
    progress: Callable[[], None],
) -> CopiedImage:  # fmt: skip
    host, _, rest = image_ref.partition("/")
    if host != settings.registry or not rest:
        raise ImageCopyError("Releases must come from Nimbora's own registry.")
    source_repo = rest.rsplit(":", 1)[0] if ":" in rest.rsplit("/", 1)[-1] else rest
    registry = _Registry(settings, source_repo)
    copier = _Copier(settings, registry, ecr, repository, progress)
    try:
        data, media_type = registry.manifest(digest)
        if media_type in INDEX_TYPES:
            user = ""
            for child in json.loads(data).get("manifests", []):
                child_user = copier.image(child["digest"])
                platform = child.get("platform") or {}
                if platform.get("os") == "linux" and platform.get("architecture") == "amd64":
                    user = child_user
            copier.put(data, media_type, digest, tag)
        elif media_type in MANIFEST_TYPES:
            user = copier.image(digest)
            copier.put(data, media_type, digest, tag)
        else:
            raise ImageCopyError(f"Unsupported image manifest type {media_type!r}.")
    except httpx.HTTPError as exc:
        raise ImageCopyError("Nimbora could not read the release from its registry.") from exc
    except ClientError as exc:
        raise ImageCopyError(f"ECR refused the image upload ({_code(exc) or 'error'}).") from exc
    except BotoCoreError as exc:
        raise ImageCopyError("Nimbora could not reach ECR. Try again.") from exc
    finally:
        registry.close()
    return CopiedImage(user=user, bytes_uploaded=copier.uploaded)
