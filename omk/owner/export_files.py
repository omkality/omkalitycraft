"""Stream authorized owner artifacts without buffering a world archive."""

import os
import re
import stat
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from omk.owner.panels import owner_backups

FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
CHUNK = 256 * 1024


@dataclass(frozen=True)
class ExportFile:
    """A trusted filename, exact byte count and stream positioned at the start."""

    filename: str
    size: int
    source: BinaryIO

    def __post_init__(self):
        if (
            not isinstance(self.filename, str)
            or not FILENAME.fullmatch(self.filename)
            or type(self.size) is not int
            or self.size <= 0
        ):
            raise ValueError("Invalid owner file header")

    def chunks(self) -> Iterator[bytes]:
        """Yield exactly the advertised bytes or fail on an interrupted stream."""
        remaining = self.size
        while remaining:
            chunk = self.source.read(min(CHUNK, remaining))
            if not chunk:
                raise OSError("Owner file transfer ended early")
            remaining -= len(chunk)
            yield chunk


@contextmanager
def backup_file(config, server, selector) -> Generator[ExportFile]:
    """Open only a finished archive from the selected server's current inventory."""
    if server not in config.servers or not isinstance(selector, str):
        raise ValueError("Неизвестная резервная копия.")
    entry = next(
        (
            row
            for row in owner_backups.inventory(config, server)
            if row.path == selector
        ),
        None,
    )
    if entry is None:
        raise ValueError("Копия больше недоступна. Обнови список.")
    path = Path(entry.path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or path.resolve(strict=True) != path:
        raise ValueError("Недопустимый путь к копии.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as source:
        actual = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(actual.st_mode)
            or not os.path.samestat(before, actual)
            or before.st_mtime_ns != actual.st_mtime_ns
            or actual.st_size != entry.bytes
        ):
            raise ValueError("Копия изменилась. Обнови список.")
        archive = path.parent.name + ".zip" if path.name == "archive.zip" else path.name
        yield ExportFile(f"{server}-{archive}", entry.bytes, source)
