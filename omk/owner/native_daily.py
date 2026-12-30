"""Index native CTE2 and Horizon ZIPs and stream only their verified world data."""

import hashlib
import os
import re
import stat
import zipfile
import zlib
from datetime import UTC, datetime
from itertools import islice
from typing import BinaryIO

from omk.backups.backup_archive import (
    MAX_FILES,
    SHA256,
    backup_path_parts,
    validate_inventory,
)
from omk.backups.backup_store import _sync_directory
from omk.owner.admin import _read_json, _write_private
from omk.owner.backup_integrity import (
    archive_sha256,
    native_archive_sha256,
    open_archive,
)
from omk.owner.owner_access import require_private
from omk.shared.fs import resolved

_STAMP = r"([0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2})"
_LAYOUT = {
    "cte2": ("forge120-rcon-v1", "simplebackups", re.compile(rf"world_{_STAMP}\.zip")),
    "horizon": ("horizon-http-v1", "backups", re.compile(rf"{_STAMP}-auto\.zip")),
}
_INDEX = "native-daily.json"
_WORLD_MAX = 16 * 1024**3
_ARCHIVE_MAX = 17 * 1024**3
_KEEP = 6


def _directory(config, server, folder):
    if server not in _LAYOUT or server not in config.servers:
        raise ValueError("Unsupported native archive profile")
    adapter, dirname, _ = _LAYOUT[server]
    directory = config.servers[server] / dirname
    if (
        getattr(config.game_consoles.get(server), "adapter", None) != adapter
        or folder != config.private / "hourly-backups" / server
        or resolved(folder) != folder
        or resolved(directory) != directory
        or not directory.is_dir()
    ):
        raise ValueError("Invalid native archive binding")
    require_private(config.private, directory=True)
    require_private(folder, directory=True)
    return directory


def _time(server, name):
    match = _LAYOUT[server][2].fullmatch(name)
    if not match:
        raise ValueError("Unexpected native archive name")
    # Both game containers write UTC in their archive names.
    stamp = datetime.strptime(match[1], "%Y-%m-%d_%H-%M-%S").replace(tzinfo=UTC)
    if stamp.year < 1980:
        raise ValueError("Invalid archive date")
    return stamp


def _stamp(path):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or not 0 < info.st_size <= _ARCHIVE_MAX
        or resolved(path) != path
    ):
        raise ValueError("Unsafe native archive")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _catalog(config, server, folder):
    path = folder / _INDEX
    if not path.exists() and not path.is_symlink():
        return {}
    doc = _read_json(path, config.private)
    files = doc.get("files")
    if (
        doc.get("schema") != 1
        or doc.get("server") != server
        or not isinstance(files, dict)
        or len(files) > _KEEP
    ):
        raise ValueError("Invalid native daily index")
    for name, row in files.items():
        _time(server, name)
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("stamp"), list)
            or len(row["stamp"]) != 5
            or any(type(n) is not int for n in row["stamp"])
            or type(row.get("bytes")) is not int
            or not 0 < row["bytes"] <= _ARCHIVE_MAX
            or any(
                not isinstance(row.get(k), str) or not SHA256.fullmatch(row[k])
                for k in ("native", "sha256")
            )
        ):
            raise ValueError("Invalid native daily entry")
    return files


class _Stream:
    """Make both index and download ZIPs non-seekable, with identical data descriptors."""

    def __init__(self, output):
        self.output = output
        self.digest = hashlib.sha256()
        self.length = 0

    def write(self, data):
        """Hash every ZIP byte, forwarding it only during an authorized download."""
        self.length += len(data)
        if self.length > _ARCHIVE_MAX:
            raise ValueError("Oversized native export")
        self.digest.update(data)
        if self.output is not None and self.output.write(data) != len(data):
            raise OSError("Short native archive write")
        return len(data)

    def flush(self):
        """Finish a streaming ZIP without closing the caller's SSH channel."""
        if self.output is not None:
            self.output.flush()


def _members(archive):
    entries = archive.infolist()
    if len(entries) > 2 * MAX_FILES or sum(e.file_size for e in entries) > _WORLD_MAX:
        raise ValueError("Native archive exceeds inventory limits")
    world = {}
    for entry in entries:
        name = entry.filename
        if entry.is_dir() or not name.startswith("world/"):
            continue
        backup_path_parts(name, path_policy="linux-server")
        if (
            entry.orig_filename != name
            or name in world
            or entry.flag_bits & 1
            or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
        ):
            raise ValueError("Unsafe native archive member")
        world[name] = entry
    if (
        len(world) > MAX_FILES
        or "world/level.dat" not in world
        or not world["world/level.dat"].file_size
    ):
        raise ValueError("Incomplete native world")
    return world


def _repack(config, path, stamp, *, output=None, expected=None):
    target = _Stream(output)
    inventory = {}
    with open_archive(path, stamp[2]) as source, zipfile.ZipFile(source) as incoming:
        world = _members(incoming)
        if expected is None:
            native = native_archive_sha256(config.private, path, source, stamp[2])
        else:
            native = archive_sha256(source, expected=expected["native"])
        # Fresh member headers omit native comments, extras, timestamps and permissions.
        with zipfile.ZipFile(target, "w") as archive:
            for name, member in world.items():
                header = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                header.compress_type = zipfile.ZIP_DEFLATED
                header.compress_level = 1
                size, digest = 0, hashlib.sha256()
                with (
                    incoming.open(member) as reader,
                    archive.open(header, "w", force_zip64=True) as writer,
                ):
                    while block := reader.read(1024**2):
                        size += len(block)
                        digest.update(block)
                        writer.write(block)
                if size != member.file_size:
                    raise ValueError("Truncated native archive member")
                inventory[name] = {"bytes": size, "sha256": digest.hexdigest()}
    validate_inventory(
        inventory, path_policy="linux-server", max_expanded_bytes=_WORLD_MAX
    )
    if _stamp(path) != stamp:
        raise ValueError("Native archive changed during export")
    return {
        "stamp": stamp,
        "native": native,
        "bytes": target.length,
        "sha256": target.digest.hexdigest(),
    }


# On Windows st_ctime records creation time. Equal size and mtime can
# survive an in-place replacement, so a cache hit must verify the bytes.
_VERIFY_CACHED_CONTENT = os.name == "nt"


def _cached(path, row):
    if _stamp(path) != row["stamp"]:
        return False
    if _VERIFY_CACHED_CONTENT:
        with open_archive(path, row["stamp"][2]) as source:
            archive_sha256(source, expected=row["native"])
    return True


def sync(config, server, folder) -> int:
    """Under the owner lock index up to six complete native ZIPs, skipping bad ones."""
    directory = _directory(config, server, folder)
    old = _catalog(config, server, folder)
    names = list(islice(directory.iterdir(), 129))
    if len(names) > 128:
        raise ValueError("Too many native archive entries")
    files, rejected = {}, 0
    for path in sorted(names, reverse=True):
        if not _LAYOUT[server][2].fullmatch(path.name):
            continue
        try:
            _time(server, path.name)
            stamp = _stamp(path)
            row = old.get(path.name)
            if row is None or row["stamp"] != stamp:
                row = _repack(config, path, stamp)
            elif not _cached(path, row):
                raise ValueError("Native archive changed while indexing")
            files[path.name] = row
        except (
            FileNotFoundError,
            ValueError,
            zipfile.BadZipFile,
            EOFError,
            zlib.error,
            NotImplementedError,
        ):
            rejected += 1
        if len(files) == _KEEP:
            break
    doc = {"schema": 1, "server": server, "rejected": rejected, "files": files}
    _write_private(folder / _INDEX, config.private, doc)
    _sync_directory(folder)
    return len(files)


def _available(config, server, folder):
    directory = _directory(config, server, folder)
    for name, row in sorted(_catalog(config, server, folder).items()):
        path = directory / name
        try:
            if not _cached(path, row):
                continue
        except FileNotFoundError, ValueError:
            continue
        digest = hashlib.sha256(f"{server}/{name}/{row['sha256']}".encode()).hexdigest()
        when = _time(server, name)
        yield (
            path,
            row,
            {
                "snapshot": "snapshot-" + digest[:32],
                "time": when.isoformat(timespec="seconds"),
                "sequence": int(when.timestamp()),
                "bytes": row["bytes"],
                "sha256": row["sha256"],
            },
        )


def exports(config, server, folder) -> list[dict]:
    """List still-retained, indexed world-only downloads in chronological order."""
    return [meta for _, _, meta in _available(config, server, folder)]


def get(config, server, folder, snapshot: str, output: BinaryIO) -> None:
    """Authenticate the original ZIP and regenerate exactly the indexed world stream."""
    for path, row, meta in _available(config, server, folder):
        if snapshot == meta["snapshot"]:
            actual = _repack(config, path, row["stamp"], output=output, expected=row)
            if actual != row:
                raise ValueError("Native export digest mismatch")
            return
    raise ValueError("Native snapshot is no longer available")


def listing(config, server, folder):
    """Offer up to six ZIPs, including Horizon history from before the switchover."""
    from omk.owner.hourly_backups import _exports  # noqa: PLC0415

    if server == "cte2":
        return exports(config, server, folder)
    if server != "horizon":
        raise ValueError("Unknown native profile")
    managed = _exports(folder)
    for row in managed:
        row["sequence"] = int(datetime.fromisoformat(row["time"]).timestamp())
    if len(managed) >= _KEEP or not (config.servers[server] / "backups").exists():
        return sorted(managed, key=lambda row: (row["sequence"], row["snapshot"]))
    legacy = exports(config, server, folder)
    return sorted(legacy + managed, key=lambda row: (row["sequence"], row["snapshot"]))[
        -_KEEP:
    ]


def download(config, server, folder, snapshot, output):
    """Read an indexed native ZIP or an already verified Horizon world archive."""
    from omk.owner.hourly_backups import _exports, export  # noqa: PLC0415

    if server == "horizon" and any(
        row["snapshot"] == snapshot for row in _exports(folder)
    ):
        export(config, server, "get " + snapshot, output)
        return
    get(config, server, folder, snapshot, output)
