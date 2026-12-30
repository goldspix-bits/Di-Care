"""A backup opens completely with its own key, or not at all."""

import io
import secrets
from pathlib import Path

import pytest

from tools.recovery import archive
from tools.recovery.archive import ArchiveError, read_archive, write_archive

KEY = bytes(range(32))
CHUNK = 64


@pytest.fixture(autouse=True)
def small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive, "CHUNK", CHUNK)


def build(folder: Path, content: dict[str, bytes], key: bytes = KEY) -> Path:
    path = folder / "backup.dcb"
    write_archive(path, key, {k: io.BytesIO(v) for k, v in content.items()})
    return path


@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 5 * CHUNK + 3])
def test_every_size_comes_back_unchanged(tmp_path: Path, size: int) -> None:
    content = {"first.dump": secrets.token_bytes(size), "facts.json": b"{}"}
    path = build(tmp_path, content)
    out = tmp_path / "out"
    assert read_archive(path, KEY, out) == ("first.dump", "facts.json")
    assert {p.name: p.read_bytes() for p in out.iterdir()} == content


def test_the_content_and_its_names_are_not_readable(tmp_path: Path) -> None:
    raw = build(tmp_path, {"marker_name": b"marker_content" * 20}).read_bytes()
    assert b"marker" not in raw
    # The same content never makes the same file twice.
    (tmp_path / "again").mkdir()
    again = build(tmp_path / "again", {"marker_name": b"marker_content" * 20})
    assert again.read_bytes() != raw


def test_a_missing_or_other_key_opens_nothing(tmp_path: Path) -> None:
    path = build(tmp_path, {"a": b"content"})
    for key in (secrets.token_bytes(32), b"", b"short", KEY + b"0"):
        with pytest.raises(ArchiveError):
            read_archive(path, key, tmp_path / "out")
        assert not (tmp_path / "out").exists()
    with pytest.raises(ArchiveError):
        build(tmp_path / "x", {"a": b""}, b"short")


def test_every_changed_byte_is_noticed(tmp_path: Path) -> None:
    path = build(tmp_path, {"a": b"content" * 30, "b": b"more"})
    raw = path.read_bytes()
    for position in range(len(raw)):
        path.write_bytes(
            raw[:position] + bytes([raw[position] ^ 1]) + raw[position + 1 :]
        )
        with pytest.raises(ArchiveError):
            read_archive(path, KEY, tmp_path / "out")
        assert not (tmp_path / "out").exists()


def test_a_shortened_or_longer_file_is_refused(tmp_path: Path) -> None:
    path = build(tmp_path, {"a": b"content" * 30, "b": b"more"})
    raw = path.read_bytes()
    for size in range(len(raw)):
        path.write_bytes(raw[:size])
        with pytest.raises(ArchiveError):
            read_archive(path, KEY, tmp_path / "out")
    for extra in (b"0", raw):
        path.write_bytes(raw + extra)
        with pytest.raises(ArchiveError):
            read_archive(path, KEY, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("name", ["../a", "a/b", "a\\b", "", ".", "..", "C:a", "nul\0"])
def test_a_name_cannot_leave_the_folder(tmp_path: Path, name: str) -> None:
    with pytest.raises(ArchiveError):
        build(tmp_path, {name: b""})


def test_existing_files_are_never_replaced(tmp_path: Path) -> None:
    path = build(tmp_path, {"a": b"first"})
    before = path.read_bytes()
    with pytest.raises(ArchiveError):
        build(tmp_path, {"a": b"second"})
    assert path.read_bytes() == before
    out = tmp_path / "out"
    out.mkdir()
    (out / "kept").write_bytes(b"kept")
    with pytest.raises(ArchiveError):
        read_archive(path, KEY, out)
    assert [p.name for p in out.iterdir()] == ["kept"]


def test_a_failed_backup_leaves_no_file(tmp_path: Path) -> None:
    class Broken(io.BytesIO):
        def read(self, size: int | None = -1, /) -> bytes:
            raise OSError("synthetic")

    with pytest.raises(OSError):
        write_archive(tmp_path / "backup.dcb", KEY, {"a": Broken()})
    assert list(tmp_path.iterdir()) == []


def test_a_second_writer_leaves_the_first_one_alone(tmp_path: Path) -> None:
    path = tmp_path / "backup.dcb"

    class Overlapping(io.BytesIO):
        """While it is read, another backup starts for the same destination."""

        started = False

        def read(self, size: int | None = -1, /) -> bytes:
            if not self.started:
                self.started = True
                with pytest.raises(ArchiveError, match="Another backup"):
                    write_archive(path, KEY, {"a": io.BytesIO(b"second")})
                assert (tmp_path / "backup.dcb.part").exists()
            return super().read(size)

    write_archive(path, KEY, {"a": Overlapping(b"first")})
    read_archive(path, KEY, tmp_path / "out")
    assert (tmp_path / "out" / "a").read_bytes() == b"first"
