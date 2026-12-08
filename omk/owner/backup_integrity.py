"""Verify complete backup files and record the first verified native digest."""

import hashlib
import json
import os
import stat
import tempfile
import zipfile
import zlib
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from omk.backups.backup_archive import SHA256
from omk.owner.admin import _private_path, _read_json
from omk.owner.owner_access import require_private


class BackupIntegrityError(ValueError):
    """The selected archive cannot be delivered as a verified copy."""


def _version(entry):
    return (
        entry.st_dev,
        entry.st_ino,
        entry.st_size,
        entry.st_mtime_ns,
        entry.st_ctime_ns,
    )


@contextmanager
def open_archive(path: Path, size: int) -> Generator[BinaryIO]:
    """Bind the download to one regular file descriptor across backup rotation."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or path.resolve(strict=True) != path:
        raise BackupIntegrityError("Invalid archive path")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as source:
        actual = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(actual.st_mode)
            or (os.name != "nt" and _version(before) != _version(actual))
            or before.st_mtime_ns != actual.st_mtime_ns
            or actual.st_size != size
        ):
            raise BackupIntegrityError("Archive changed before it could be opened")
        yield source


def archive_sha256(source: BinaryIO, expected: str | None = None) -> str:
    """Hash the already-open archive and rewind it for the checked transfer."""
    source.seek(0)
    digest = hashlib.file_digest(source, "sha256").hexdigest()
    source.seek(0)
    if expected is not None and digest != expected:
        raise BackupIntegrityError("Backup SHA-256 mismatch")
    return digest


def _native_crc(source):
    try:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            if (
                len({info.filename for info in members}) != len(members)
                or not any(
                    info.file_size > 0
                    and not info.is_dir()
                    and PurePosixPath(info.filename).name == "level.dat"
                    for info in members
                )
                or archive.testzip() is not None
            ):
                raise zipfile.BadZipFile("Missing world data or invalid CRC")
    except OSError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error:
        raise BackupIntegrityError("Native backup ZIP verification failed") from None


def _save_first_receipt(path, private, receipt):
    # Publish a complete record without replacing an earlier attestation.
    with tempfile.NamedTemporaryFile(
        dir=private, prefix=".backup-", delete=False
    ) as file:
        temporary = Path(file.name)
        try:
            file.write(json.dumps(receipt).encode("ascii"))
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            file.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(temporary, path)
        except FileExistsError:
            if _read_json(path, private) != receipt:
                raise BackupIntegrityError(
                    "Conflicting native backup attestations"
                ) from None
    finally:
        temporary.unlink(missing_ok=True)


def native_receipt(private: Path, path: Path) -> Path:
    """Locate the private attestation for this native backup name."""
    key = hashlib.sha256(os.fsencode(path)).hexdigest()
    return _private_path(private, f"native-backup-{key}.json")


def native_archive_sha256(
    private: Path, path: Path, source: BinaryIO, size: int
) -> str:
    """Use a stored digest or verify the ZIP CRCs before establishing one."""
    receipt_path = native_receipt(private, path)
    if receipt_path.exists():
        receipt = _read_json(receipt_path, private)
        digest = receipt.get("sha256")
        if (
            set(receipt) != {"bytes", "sha256"}
            or receipt["bytes"] != size
            or not isinstance(digest, str)
            or not SHA256.fullmatch(digest)
        ):
            raise BackupIntegrityError("Invalid native backup attestation")
        return archive_sha256(source, digest)

    require_private(private, directory=True)
    before = _version(os.fstat(source.fileno()))
    _native_crc(source)
    digest = archive_sha256(source)
    if _version(os.fstat(source.fileno())) != before:
        raise BackupIntegrityError("Native backup changed during verification")
    _save_first_receipt(receipt_path, private, {"bytes": size, "sha256": digest})
    return digest
