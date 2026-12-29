from __future__ import annotations

import tarfile
from pathlib import Path

import pytest

from nimbora.modules.sources import archive
from nimbora.modules.sources.archive import ArchiveError, open_archive
from tests.helpers.archives import regular, symlink, targz, write, zipped


def test_reads_regular_files_and_strips_github_root(tmp_path: Path) -> None:
    path = write(
        tmp_path, targz({"package.json": "{}", "src/index.js": "x"}, root="acme-web-1a2b3c")
    )
    with open_archive(path) as tree:
        assert tree.paths == ["package.json", "src/index.js"]
        assert tree.read_text("package.json") == "{}"


def test_hostile_tar_members_are_invisible(tmp_path: Path) -> None:
    data = targz(
        {"ok.txt": "fine"},
        root=None,
        extra=[
            symlink("link-to-passwd", "/etc/passwd"),
            regular("../escape.txt"),
            regular("/abs/path.txt"),
            regular("a/../../b.txt"),
        ],
    )
    with open_archive(write(tmp_path, data)) as tree:
        assert tree.paths == ["ok.txt"]
        assert tree.skipped == 4
        assert tree.read("link-to-passwd") is None


def test_zip_symlinks_and_traversal_are_skipped(tmp_path: Path) -> None:
    data = zipped(
        {"index.html": "<h1>hi</h1>", "../evil.txt": "x", "C:/windows.txt": "x"},
        symlinks={"secret": "/etc/shadow"},
    )
    with open_archive(write(tmp_path, data, "src.zip")) as tree:
        assert tree.paths == ["index.html"]
        assert tree.skipped == 3


def test_reads_are_capped(tmp_path: Path) -> None:
    path = write(tmp_path, targz({"big.json": "x" * 300_000}))
    with open_archive(path) as tree:
        assert tree.read("big.json") is None  # over the 256 KiB manifest cap
        assert tree.read("big.json", max_bytes=400_000) is not None


def test_entry_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive, "MAX_ENTRIES", 5)
    path = write(tmp_path, targz({f"f{i}.txt": "x" for i in range(10)}))
    with pytest.raises(ArchiveError, match="more than 5 entries"), open_archive(path):
        pass


def test_declared_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive, "MAX_TOTAL_UNCOMPRESSED", 100)
    path = write(tmp_path, targz({"a.txt": "x" * 200}))
    with pytest.raises(ArchiveError, match="too large"), open_archive(path):
        pass


@pytest.mark.parametrize(
    "data", [b"not an archive at all", b"PK\x03\x04garbage", b"\x1f\x8b\x08garbage"]
)
def test_invalid_archives(tmp_path: Path, data: bytes) -> None:
    with pytest.raises(ArchiveError), open_archive(write(tmp_path, data)):
        pass


def test_truncated_tar(tmp_path: Path) -> None:
    files = {f"f{i}.txt": "x" * 5_000 for i in range(20)}
    data = targz(files)
    with pytest.raises(ArchiveError), open_archive(write(tmp_path, data[: len(data) // 2])):
        pass


def test_subtree_for_monorepos(tmp_path: Path) -> None:
    path = write(tmp_path, targz({"apps/web/package.json": "{}", "apps/api/go.mod": "module x"}))
    with open_archive(path) as tree:
        web = tree.subtree("apps/web/")
        assert web.paths == ["package.json"]
        assert web.read_text("package.json") == "{}"
        with pytest.raises(ArchiveError, match="does not exist"):
            tree.subtree("apps/nope")
        with pytest.raises(ArchiveError):
            tree.subtree("../etc")


def test_tar_without_common_root(tmp_path: Path) -> None:
    path = write(tmp_path, targz({"a/x.txt": "1", "b/y.txt": "2"}, root=None))
    with open_archive(path) as tree:
        assert tree.paths == ["a/x.txt", "b/y.txt"]


def test_directories_and_fifos(tmp_path: Path) -> None:
    fifo = tarfile.TarInfo("pipe")
    fifo.type = tarfile.FIFOTYPE
    path = write(tmp_path, targz({"a.txt": "1"}, root=None, extra=[fifo]))
    with open_archive(path) as tree:
        assert tree.paths == ["a.txt"]
