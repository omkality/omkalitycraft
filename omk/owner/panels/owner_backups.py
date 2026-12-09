"""The backup inventory and manual backup operation shared by both owner clients."""

import stat
import time
import zipfile
from datetime import datetime
from itertools import islice
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, computed_field

from omk.deployment.ingress import operations_clear
from omk.labs.recovery.recovery_console import command
from omk.owner import admin_backups, hourly_backups
from omk.owner.backup_integrity import (
    BackupIntegrityError,
    native_archive_sha256,
    native_receipt,
    open_archive,
)
from omk.owner.game_adapter import is_pumpkin
from omk.owner.horizon_console import is_horizon
from omk.owner.hourly_backup_schedule import MOSCOW

NATIVE_BACKUP_TIMEOUT = 15 * 60


class BackupEntry(BaseModel):
    """Describe one completed archive at its verified server path."""

    model_config = ConfigDict(extra="forbid", strict=True)
    time: int = Field(ge=0)
    bytes: int = Field(gt=0)
    path: str = Field(min_length=1, max_length=512)
    sha256: str | None = Field(default=None, exclude=True, pattern=r"^[a-f0-9]{64}$")

    @computed_field
    @property
    def clock(self) -> str:
        """Return the archive's creation time in the owner dashboard timezone."""
        return datetime.fromtimestamp(self.time, MOSCOW).strftime("%d.%m.%Y %H:%M МСК")


def _native_files(root: Path):
    folder = root / "simplebackups"
    if not folder.exists():
        return {}
    if not folder.is_dir() or folder.resolve() != folder:
        raise ValueError("Invalid native backup directory")
    records = {}
    for path in islice(folder.iterdir(), 128):
        if not path.name.startswith("world_") or path.suffix != ".zip":
            continue
        try:
            entry = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(entry.st_mode) or not entry.st_size:
            continue
        if any(ord(char) < 32 or ord(char) == 127 for char in str(path)):
            continue
        records[path] = entry
    return records


def _complete_native_archive(path, entry):
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.namelist()
            if not any(Path(name).name == "level.dat" for name in members):
                return False
        current = path.lstat()
        return (
            current.st_ino == entry.st_ino
            and current.st_dev == entry.st_dev
            and current.st_size == entry.st_size
            and current.st_mtime_ns == entry.st_mtime_ns
        )
    except OSError, EOFError, RuntimeError, zipfile.BadZipFile:
        return False


def inventory(config, server):
    """List completed archives in descending time order."""
    endpoint = config.game_consoles.get(server)
    if endpoint is not None and not is_pumpkin(endpoint) and not is_horizon(endpoint):
        rows = [
            BackupEntry(time=int(entry.st_mtime), bytes=entry.st_size, path=str(path))
            for path, entry in _native_files(config.servers[server]).items()
            if _complete_native_archive(path, entry)
        ]
    else:
        rows = []
    folder = hourly_backups._path(config, server)
    if folder.exists():
        rows.extend(
            [
                BackupEntry(
                    time=int(datetime.fromisoformat(row["time"]).timestamp()),
                    bytes=row["bytes"],
                    path=str(folder / "store" / row["snapshot"] / "archive.zip"),
                    sha256=row["sha256"],
                )
                for row in hourly_backups._exports(folder)
            ]
        )
    return sorted(rows, key=lambda row: (row.time, row.path), reverse=True)[:6]


def attest_native(config, server):
    """Check newly completed automatic archives outside inventory requests."""
    if server not in config.game_consoles:
        raise ValueError("No native backup inventory")
    failures = 0
    for row in inventory(config, server):
        if row.sha256 is not None:
            continue
        path = Path(row.path)
        if native_receipt(config.private, path).exists():
            continue
        try:
            with open_archive(path, row.bytes) as source:
                native_archive_sha256(config.private, path, source, row.bytes)
        except FileNotFoundError:
            continue  # Retention removed the archive after enumeration.
        except BackupIntegrityError:
            failures += 1
    return failures


def _create_native(config, server):
    from omk.owner.panels.owner_console import game_credential  # noqa: PLC0415

    root = config.servers[server]
    with admin_backups.locked(config):
        operations_clear(config, server)
        previous = _native_files(root)
        endpoint, password = game_credential(config, server)
        reply = command(endpoint, password, "simplebackups backup start", timeout=15)
        if any(
            word in reply.casefold() for word in ("unknown command", "already running")
        ):
            raise ValueError("The native server did not start a new backup")
        deadline = time.monotonic() + NATIVE_BACKUP_TIMEOUT
        while time.monotonic() < deadline:
            for path, entry in _native_files(root).items():
                if path not in previous and _complete_native_archive(path, entry):
                    with open_archive(path, entry.st_size) as source:
                        native_archive_sha256(
                            config.private, path, source, entry.st_size
                        )
                    return BackupEntry(
                        time=int(entry.st_mtime), bytes=entry.st_size, path=str(path)
                    )
            time.sleep(2)
    raise TimeoutError("Native backup completion was not confirmed")


def create(config, server):
    """Request one snapshot and return only after an archive has been verified."""
    endpoint = config.game_consoles.get(server)
    if is_horizon(endpoint):
        from omk.owner.horizon_backups import create as create_horizon  # noqa: PLC0415

        row = create_horizon(config, server)
    elif is_pumpkin(endpoint):
        from omk.owner.pumpkin_backup import create as create_pumpkin  # noqa: PLC0415

        row = create_pumpkin(config, server)
    elif server in config.game_consoles:
        return _create_native(config, server)
    else:
        row = hourly_backups.run(config, server, manual=True)
    if not isinstance(row, dict):
        raise ValueError("Managed backup completion was not confirmed")
    folder = hourly_backups._path(config, server)
    path = folder / "store" / row["id"] / "archive.zip"
    return BackupEntry(
        time=int(path.stat().st_mtime), bytes=path.stat().st_size, path=str(path)
    )
