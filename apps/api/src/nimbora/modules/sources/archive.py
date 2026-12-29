"""Read untrusted source archives without extracting or executing anything.

Only regular files with clean relative paths are visible. Symlinks, hard links, devices,
absolute paths, and paths containing ``..`` are skipped. Limits bound memory and CPU use.
"""

from __future__ import annotations

import posixpath
import tarfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Protocol

MAX_ENTRIES = 20_000
MAX_TOTAL_UNCOMPRESSED = 2 * 1024 * 1024 * 1024
MAX_READ_BYTES = 256 * 1024


class ArchiveError(Exception):
    """Messages are safe to show to users."""


def _clean(name: str) -> str | None:
    name = name.replace("\\", "/")
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return None
    norm = posixpath.normpath(name)
    if norm in (".", "") or norm.startswith("../") or norm == ".." or "/../" in f"/{norm}/":
        return None
    return norm


class _Reader(Protocol):
    def read(self, path: str, max_bytes: int) -> bytes | None: ...

    def open(self, path: str) -> IO[bytes] | None: ...

    def executable(self, path: str) -> bool: ...


@dataclass
class SourceTree:
    """Regular files of an archive (optionally narrowed to a subdirectory)."""

    files: dict[str, int]  # path -> declared size
    _reader: _Reader
    _prefix: str = ""
    skipped: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def paths(self) -> list[str]:
        return sorted(self.files)

    def exists(self, path: str) -> bool:
        return path in self.files

    def read(self, path: str, max_bytes: int = MAX_READ_BYTES) -> bytes | None:
        """File content, or None if missing or larger than ``max_bytes``."""
        size = self.files.get(path)
        if size is None or size > max_bytes:
            return None
        return self._reader.read(self._prefix + path, max_bytes)

    def read_text(self, path: str, max_bytes: int = MAX_READ_BYTES) -> str | None:
        data = self.read(path, max_bytes)
        return None if data is None else data.decode("utf-8", errors="replace")

    def copy_to(self, dest: Path, *, max_total_bytes: int) -> int:
        """Write the regular files to ``dest`` (which must be empty). Returns bytes written.

        Only data is written: no symlinks, devices, or setuid bits. Paths were cleaned when the
        archive was opened, and each target is checked to stay inside ``dest``.
        """
        root = dest.resolve()
        total = 0
        for path in self.paths:
            target = (root / path).resolve()
            if not target.is_relative_to(root):  # pragma: no cover - paths are pre-cleaned
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            src = self._reader.open(self._prefix + path)
            if src is None:
                continue
            with src, target.open("xb") as out:
                while chunk := src.read(1024 * 1024):
                    total += len(chunk)
                    if total > max_total_bytes:
                        raise ArchiveError(
                            f"The source is larger than the {max_total_bytes // (1024 * 1024)} "
                            "MiB build context limit."
                        )
                    out.write(chunk)
            target.chmod(0o755 if self._reader.executable(self._prefix + path) else 0o644)
        return total

    def subtree(self, directory: str) -> SourceTree:
        clean = _clean(directory.strip("/"))
        if not directory.strip("/"):
            return self
        if clean is None:
            raise ArchiveError("The root directory must be a relative path inside the repository.")
        prefix = clean + "/"
        files = {p[len(prefix) :]: s for p, s in self.files.items() if p.startswith(prefix)}
        if not files:
            raise ArchiveError(f"The directory '{clean}' does not exist in the source.")
        return SourceTree(files, self._reader, self._prefix + prefix, self.skipped, self.notes)


class _TarReader:
    def __init__(self, tar: tarfile.TarFile, members: dict[str, tarfile.TarInfo]) -> None:
        self._tar = tar
        self._members = members

    def read(self, path: str, max_bytes: int) -> bytes | None:
        member = self._members.get(path)
        if member is None:
            return None
        f = self._tar.extractfile(member)
        return None if f is None else f.read(max_bytes + 1)[:max_bytes]

    def open(self, path: str) -> IO[bytes] | None:
        member = self._members.get(path)
        return None if member is None else self._tar.extractfile(member)

    def executable(self, path: str) -> bool:
        member = self._members.get(path)
        return bool(member is not None and member.mode & 0o111)


class _ZipReader:
    def __init__(self, zf: zipfile.ZipFile, members: dict[str, zipfile.ZipInfo]) -> None:
        self._zf = zf
        self._members = members

    def read(self, path: str, max_bytes: int) -> bytes | None:
        info = self._members.get(path)
        if info is None:
            return None
        with self._zf.open(info) as f:
            return f.read(max_bytes + 1)[:max_bytes]

    def open(self, path: str) -> IO[bytes] | None:
        info = self._members.get(path)
        return None if info is None else self._zf.open(info)

    def executable(self, path: str) -> bool:
        info = self._members.get(path)
        return bool(info is not None and (info.external_attr >> 16) & 0o111)


def _strip_common_root(names: list[str]) -> str:
    """GitHub tarballs wrap everything in ``owner-repo-sha/``; strip a single shared root."""
    tops = {n.split("/", 1)[0] for n in names}
    if len(tops) == 1 and all("/" in n for n in names):
        return next(iter(tops)) + "/"
    return ""


def _check_limits(count: int, total: int) -> None:
    if count > MAX_ENTRIES:
        raise ArchiveError(f"The archive has more than {MAX_ENTRIES} entries.")
    if total > MAX_TOTAL_UNCOMPRESSED:
        raise ArchiveError("The archive is too large when uncompressed (limit 2 GiB).")


@contextmanager
def open_archive(path: Path) -> Iterator[SourceTree]:
    """Open a .tar.gz/.tgz/.tar or .zip archive as a read-only SourceTree."""
    with path.open("rb") as raw:
        head = raw.read(4)
        raw.seek(0)
        if head.startswith(b"PK"):
            with _open_zip(raw) as tree:
                yield tree
        else:
            with _open_tar(raw) as tree:
                yield tree


@contextmanager
def _open_tar(raw: IO[bytes]) -> Iterator[SourceTree]:
    try:
        tar = tarfile.open(fileobj=raw, mode="r:*")  # noqa: SIM115 - closed below
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ArchiveError("The file is not a valid .tar.gz or .zip archive.") from exc
    try:
        members: dict[str, tarfile.TarInfo] = {}
        skipped = count = total = 0
        try:
            for m in tar:
                count += 1
                total += max(m.size, 0)
                _check_limits(count, total)
                name = _clean(m.name)
                if not m.isreg() or name is None:
                    skipped += 0 if m.isdir() else 1
                    continue
                members[name] = m
        except (tarfile.TarError, OSError, EOFError) as exc:
            raise ArchiveError("The archive is corrupt or truncated.") from exc
        prefix = _strip_common_root(list(members))
        files = {n[len(prefix) :]: m.size for n, m in members.items()}
        reader = _TarReader(tar, {n[len(prefix) :]: m for n, m in members.items()})
        yield SourceTree(files, reader, "", skipped)
    finally:
        tar.close()


@contextmanager
def _open_zip(raw: IO[bytes]) -> Iterator[SourceTree]:
    try:
        zf = zipfile.ZipFile(raw)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ArchiveError("The file is not a valid .tar.gz or .zip archive.") from exc
    try:
        infos = zf.infolist()
        _check_limits(len(infos), sum(i.file_size for i in infos))
        members: dict[str, zipfile.ZipInfo] = {}
        skipped = 0
        for info in infos:
            if info.is_dir():
                continue
            # Unix symlinks in zip files are flagged in the high bits of external_attr.
            mode = info.external_attr >> 16
            is_symlink = (mode & 0o170000) == 0o120000
            name = _clean(info.filename)
            if is_symlink or name is None:
                skipped += 1
                continue
            members[name] = info
        prefix = _strip_common_root(list(members))
        files = {n[len(prefix) :]: i.file_size for n, i in members.items()}
        reader = _ZipReader(zf, {n[len(prefix) :]: i for n, i in members.items()})
        yield SourceTree(files, reader, "", skipped)
    finally:
        zf.close()
