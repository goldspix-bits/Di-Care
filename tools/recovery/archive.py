"""One encrypted, tamper-evident file for a whole backup.

The file is a header followed by sealed chunks. Every chunk carries its number
and whether it is the last one, so a changed, missing, moved or added chunk
fails. Nothing reaches its destination before the whole file has been verified.
"""

import hashlib
import hmac
import json
import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import IO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"DICARE-BACKUP-1\n"
CHUNK = 1024 * 1024
_TAG = 16
_PREFIX = 8  # Random for each file. Four counter bytes complete the nonce.


class ArchiveError(Exception):
    """This file must not be restored."""


def _cipher(key: bytes, prefix: bytes) -> tuple[AESGCM, bytes]:
    """A separate key for each file, so that a nonce can never repeat."""
    if len(key) != 32:
        raise ArchiveError("The key must have 32 bytes")
    return AESGCM(hmac.digest(key, b"file" + prefix, "sha256")), hmac.digest(
        key, b"name" + prefix, "sha256"
    )


def _check_name(name: str) -> None:
    if not name or name.strip(".") == "" or set(name) & set('/\\:\0<>"|?*'):
        raise ArchiveError("Invalid entry name")


def _plain(entries: Mapping[str, IO[bytes]]) -> Iterator[bytes]:
    """Each entry in pieces, then an index with every size and digest."""
    index = []
    for name, stream in entries.items():
        size, digest = 0, hashlib.sha256()
        while piece := stream.read(CHUNK):
            size += len(piece)
            digest.update(piece)
            yield piece
        index.append({"name": name, "size": size, "sha256": digest.hexdigest()})
    encoded = json.dumps(index).encode()
    yield encoded + len(encoded).to_bytes(8, "big")


def _blocks(pieces: Iterator[bytes]) -> Iterator[tuple[bytes, bool]]:
    """Regroup into full chunks, and mark the last one."""
    waiting = bytearray()
    for piece in pieces:
        waiting += piece
        while len(waiting) > CHUNK:
            yield bytes(waiting[:CHUNK]), False
            del waiting[:CHUNK]
    yield bytes(waiting), True


def write_archive(path: Path, key: bytes, entries: Mapping[str, IO[bytes]]) -> None:
    for name in entries:
        _check_name(name)
    prefix = os.urandom(_PREFIX)
    cipher, fingerprint = _cipher(key, prefix)
    header = MAGIC + prefix + fingerprint
    if path.exists():
        raise ArchiveError("The backup file already exists")
    part = path.with_name(path.name + ".part")
    try:
        file = part.open("xb")
    except FileExistsError as exc:
        # It belongs to somebody else, so it stays.
        raise ArchiveError(
            f"Another backup writes {part.name}, or left it behind"
        ) from exc
    try:
        with file:
            file.write(header)
            for number, (block, last) in enumerate(_blocks(_plain(entries))):
                nonce = prefix + number.to_bytes(4, "big")
                file.write(cipher.encrypt(nonce, block, header + bytes([last])))
            file.flush()
            os.fsync(file.fileno())
        part.rename(path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _open(file: IO[bytes], key: bytes) -> Iterator[bytes]:
    size = len(MAGIC) + _PREFIX + 32
    header = file.read(size)
    if len(header) != size or not header.startswith(MAGIC):
        raise ArchiveError("This is not a backup file")
    prefix = header[len(MAGIC) : len(MAGIC) + _PREFIX]
    cipher, fingerprint = _cipher(key, prefix)
    if not hmac.compare_digest(fingerprint, header[-32:]):
        raise ArchiveError("The key does not belong to this backup")
    number, block = 0, file.read(CHUNK + _TAG)
    while True:
        following = file.read(CHUNK + _TAG)
        try:
            yield cipher.decrypt(
                prefix + number.to_bytes(4, "big"),
                block,
                header + bytes([not following]),
            )
        except (InvalidTag, ValueError) as exc:
            raise ArchiveError("The backup is damaged or incomplete") from exc
        if not following:
            return
        number, block = number + 1, following


def read_archive(path: Path, key: bytes, folder: Path) -> tuple[str, ...]:
    """Verify the whole file, then make its entries appear in a new folder."""
    if folder.exists():
        raise ArchiveError("The destination folder already exists")
    folder.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".restore-", dir=folder.parent))
    try:
        whole = work / "whole"
        with path.open("rb") as source, whole.open("wb") as target:
            for block in _open(source, key):
                target.write(block)
        names = _split(whole, work / "entries")
        (work / "entries").rename(folder)
        return names
    except OSError as exc:
        raise ArchiveError("The backup cannot be read") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _split(whole: Path, folder: Path) -> tuple[str, ...]:
    folder.mkdir()
    total = whole.stat().st_size
    with whole.open("rb") as file:
        file.seek(max(0, total - 8))
        length = int.from_bytes(file.read(8), "big")
        if length > total - 8:
            raise ArchiveError("The backup has no index")
        file.seek(total - 8 - length)
        index = json.loads(file.read(length))
        file.seek(0)
        for entry in index:
            _check_name(entry["name"])
            left, digest = entry["size"], hashlib.sha256()
            with (folder / entry["name"]).open("xb") as target:
                while left:
                    piece = file.read(min(CHUNK, left))
                    if not piece:
                        raise ArchiveError("An entry is incomplete")
                    left -= len(piece)
                    digest.update(piece)
                    target.write(piece)
            if digest.hexdigest() != entry["sha256"]:
                raise ArchiveError("An entry does not match its digest")
        if file.tell() != total - 8 - length:
            raise ArchiveError("The backup holds more than its index")
    return tuple(entry["name"] for entry in index)
