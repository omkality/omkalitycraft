"""Stream authorized owner artifacts without buffering a world archive."""

import hashlib
import re
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from omk.backups.backup_archive import SHA256
from omk.owner.backup_integrity import (
    BackupIntegrityError,
    archive_sha256,
    native_archive_sha256,
    open_archive,
)
from omk.owner.panels import owner_backups

FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
CHUNK = 256 * 1024


@dataclass(frozen=True)
class ExportFile:
    """A trusted filename, exact byte count and stream positioned at the start."""

    filename: str
    size: int
    source: BinaryIO
    sha256: str | None = None

    def __post_init__(self):
        if (
            not isinstance(self.filename, str)
            or not FILENAME.fullmatch(self.filename)
            or type(self.size) is not int
            or self.size <= 0
            or (
                self.sha256 is not None
                and (
                    not isinstance(self.sha256, str)
                    or not SHA256.fullmatch(self.sha256)
                )
            )
        ):
            raise ValueError("Invalid owner file header")

    def chunks(self) -> Iterator[bytes]:
        """Withhold the final chunk until the bytes sent match the expected digest."""
        remaining = self.size
        digest = hashlib.sha256() if self.sha256 is not None else None
        while remaining:
            chunk = self.source.read(min(CHUNK, remaining))
            if not chunk:
                raise OSError("Owner file transfer ended early")
            remaining -= len(chunk)
            if digest is not None:
                digest.update(chunk)
                if not remaining and digest.hexdigest() != self.sha256:
                    raise BackupIntegrityError("Archive changed during delivery")
            yield chunk


@contextmanager
def backup_file(config, server, selector) -> Generator[ExportFile]:
    """Open and verify only an archive from the selected server's current inventory."""
    if server not in config.servers or not isinstance(selector, str):
        raise ValueError("Неизвестная резервная копия.")
    native = server in config.game_consoles
    try:
        entry = next(
            (
                row
                for row in owner_backups.inventory(config, server)
                if row.path == selector
            ),
            None,
        )
    except ValueError as error:
        raise BackupIntegrityError("Invalid backup inventory") from error
    if entry is None:
        raise ValueError("Копия больше недоступна. Обнови список.")
    path = Path(entry.path)
    with open_archive(path, entry.bytes) as source:
        if entry.sha256 is not None:
            digest = archive_sha256(source, entry.sha256)
        elif native and path.parent == config.servers[server] / "simplebackups":
            digest = native_archive_sha256(config.private, path, source, entry.bytes)
        else:
            raise BackupIntegrityError("Missing managed backup checksum")
        archive = path.parent.name + ".zip" if path.name == "archive.zip" else path.name
        yield ExportFile(f"{server}-{archive}", entry.bytes, source, digest)
