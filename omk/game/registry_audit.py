"""Read-only Forge saved-registry comparison, never a world converter."""

import gzip
import hashlib
import io
import re
import zipfile
import zlib
from pathlib import Path

from omk.backups.backup_archive import regular_file, verify_archive
from omk.backups.backup_store import read_snapshot_manifest
from omk.shared.nbt import MAX_BYTES, read_nbt

CRITICAL = frozenset(
    {"minecraft:blocks", "minecraft:items", "minecraft:entities", "minecraft:biomes"}
)
MAX_DETAILS = 100
MAX_BACKUP_EXPANDED_BYTES = 1024**4
BACKUP_LAYOUTS = (("archive.zip", "manifest.json"), ("world.zip", "world.json"))


def add_upgrade_commands(sub):
    upgrade = sub.add_parser("upgrade", help="Read-only modpack upgrade checks")
    audit = upgrade.add_subparsers(dest="action", required=True).add_parser(
        "registry-audit",
        help="Compare stopped Forge level.dat files or backup directories",
    )
    for name in ("source", "target"):
        audit.add_argument(
            "--" + name,
            type=Path,
            required=True,
            help="A stopped level.dat copy or a directory with a world ZIP and its manifest",
        )


def _ordinary_path(path):
    # Checking only the leaf would permit a parent symlink/junction into live data.
    path = path.absolute()
    for entry in (path, *path.parents):
        if entry.is_symlink() or entry.is_junction():
            raise ValueError("Linked registry input")
    return path


def _field(compound, key, kind):
    tag = compound.get(key)
    if tag is None or tag.kind != kind:
        raise ValueError("Invalid Forge registry structure")
    return tag.value


def _name(value):
    # Legacy names include Galacticraft's "outer space" biomes and multi-colon
    # registry groups. Preserve exact names instead of applying modern ID rules.
    if (
        not isinstance(value, str)
        or not 3 <= len(value) <= 256
        or ":" not in value
        or value.startswith(":")
        or value.endswith(":")
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise ValueError("Invalid saved registry name")
    return value


def read_registries(path):
    """Read a stopped level.dat copy directly or from a verified snapshot."""
    path = _ordinary_path(Path(path))
    if path.is_dir():
        return _read_backup(path)
    if not 0 < regular_file(path) <= MAX_BYTES:
        raise ValueError("Oversized registry input")
    with path.open("rb") as file:
        raw = file.read(MAX_BYTES + 1)
    return _read_level(raw)


def _read_backup(directory):
    pairs = [
        (directory / archive, directory / manifest)
        for archive, manifest in BACKUP_LAYOUTS
        if (directory / archive).exists() and (directory / manifest).exists()
    ]
    if len(pairs) != 1:
        raise ValueError("Expected one complete world backup and its manifest")
    archive, metadata = pairs[0]
    manifest = read_snapshot_manifest(archive, metadata)
    files = manifest["files"]
    if not isinstance(files, dict):
        raise ValueError("Invalid world backup inventory")
    levels = [
        name for name in files if re.fullmatch(r"[A-Za-z0-9_-]{1,64}/level\.dat", name)
    ]
    if len(levels) != 1:
        raise ValueError("Expected one world root in the backup")
    level = levels[0]
    prefix = level.removesuffix("level.dat")
    if any(not name.startswith(prefix) for name in files):
        raise ValueError("Unexpected file outside the backup world root")
    level_entry = files[level]
    size = level_entry.get("bytes") if isinstance(level_entry, dict) else None
    if type(size) is not int or not 0 < size <= MAX_BYTES:
        raise ValueError("Invalid backup level size")
    before = archive.stat()
    digest = verify_archive(
        archive,
        files,
        manifest["sha256"],
        max_expanded_bytes=MAX_BACKUP_EXPANDED_BYTES,
        path_policy="linux-server",
    )
    with zipfile.ZipFile(archive) as packed:
        info = packed.getinfo(level)
        if info.file_size != size:
            raise ValueError("Invalid backup level size")
        with packed.open(info) as stream:
            raw = stream.read(MAX_BYTES + 1)
    after = archive.stat()
    if (
        any(
            getattr(before, key) != getattr(after, key)
            for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
        )
        or len(raw) != size
        or hashlib.sha256(raw).hexdigest() != level_entry["sha256"]
    ):
        raise ValueError("World backup changed while reading its level")
    return {**_read_level(raw), "backup_sha256": digest}


def _read_level(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError("Oversized registry input")
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as file:
        nbt = file.read(MAX_BYTES + 1)
    _, root = read_nbt(nbt)
    saved = _field(_field(root, "FML", 10), "Registries", 10)
    if not saved.keys() >= CRITICAL or len(saved) > 128:
        raise ValueError("Incomplete or oversized Forge registry set")
    registries = {}
    for name, registry in saved.items():
        _name(name)
        if registry.kind != 10:
            raise ValueError("Invalid Forge registry")
        child, entries = _field(registry.value, "ids", 9)
        if child not in {0, 10} or (child == 0 and entries) or len(entries) > 32768:
            raise ValueError("Invalid Forge registry entries")
        names, numbers = {}, set()
        for entry in entries:
            key = _name(_field(entry.value, "K", 8))
            number = _field(entry.value, "V", 3)
            if not 0 <= number <= 2147483647 or key in names or number in numbers:
                raise ValueError("Ambiguous saved registry mapping")
            names[key] = number
            numbers.add(number)
        registries[name] = names
    return {"sha256": hashlib.sha256(raw).hexdigest(), "registries": registries}


def _details(names):
    values = sorted(names)
    return {
        "count": len(values),
        "names": values[:MAX_DETAILS],
        "truncated": len(values) > MAX_DETAILS,
    }


def compare_registries(source, target):
    before, after = source["registries"], target["registries"]
    groups = {}
    for name in sorted(before.keys() | after.keys()):
        old, new = before.get(name, {}), after.get(name, {})
        shared = old.keys() & new.keys()
        groups[name] = {
            "source_present": name in before,
            "target_present": name in after,
            "source_count": len(old),
            "target_count": len(new),
            "removed": _details(old.keys() - new.keys()),
            "added": _details(new.keys() - old.keys()),
            "numeric_id_changes": sum(old[key] != new[key] for key in shared),
        }
    review = bool(before.keys() - after.keys()) or any(
        group["removed"]["count"] for group in groups.values()
    )
    report = {
        "ok": not review,
        "read_only": True,
        "upgrade_accepted": False,
        "requires_registry_review": review,
        "coverage": "Saved registry names/IDs only; not aliases, datafixers or world contents",
        "sha256": {"source": source["sha256"], "target": target["sha256"]},
        "detail_limit_per_change": MAX_DETAILS,
        "registries": groups,
    }
    archives = {
        key: recorded["backup_sha256"]
        for key, recorded in (("source", source), ("target", target))
        if "backup_sha256" in recorded
    }
    if archives:
        report["backup_sha256"] = archives
    return report


def audit_registry_files(args):
    try:
        return compare_registries(
            read_registries(args.source), read_registries(args.target)
        )
    except (
        OSError,
        ValueError,
        EOFError,
        UnicodeError,
        TypeError,
        KeyError,
        NotImplementedError,
        zipfile.BadZipFile,
        zlib.error,
    ):
        return {
            "ok": False,
            "read_only": True,
            "upgrade_accepted": False,
            "error": "Unreadable or invalid Forge registry input",
        }
