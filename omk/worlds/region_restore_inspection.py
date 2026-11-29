"""Check a selected Forge 1.12.2 overworld area against a verified cold backup."""

import hashlib
import math
import re
import zipfile
import zlib
from pathlib import Path

from omk.backups.backup_archive import regular_file
from omk.backups.backup_store import BackupPolicy, BackupStore, _directory
from omk.backups.ftb_restore_authority import nbt
from omk.shared.nbt import MAX_BYTES
from omk.worlds import forge112_regions as anvil

MAX_CHUNKS = 64
MAX_COORDINATE = 29_999_983

REASONS = {
    "selection": "Use ordered integer coordinates inside the world and up to 64 chunks",
    "snapshot": "The selected verified cold backup is unavailable",
    "world": "The backup and stopped save differ in world name, seed or generator",
    "format": "The saves differ in Forge format, saved mods or registry, or have unreadable level data",
    "border": "The selected area must fit within a stationary saved world border",
    "coverage": "The selected chunks must be present and readable in both saves",
    "terrain": "The selected chunks must be fully generated in both saves",
    "whole_chunks": "Use whole chunk boundaries (minimum multiple of 16, maximum last block of a chunk)",
    "entities": "A selected chunk contains saved entities; review them before restoring",
    "entities_selection": "Entity restoration requires all six cuboid coordinates",
    "entity_type": "Only independent armor stands are supported inside a region with entity restoration",
    "entity_boundary": "An entity or its attachment crosses the selected area or its saved chunk",
    "entity_conflict": "A restored entity identity is duplicated or exists outside the selection",
    "lighting": "The two saves do not have compatible lighting at the edges of this selection",
    "heightmap": "The mixed column's highest light-blocking block cannot be determined from the saves",
    "section_fields": "A changed chunk section contains unsupported saved fields",
    "size": "The restored region would exceed the supported Anvil file size",
}


class InspectionRefused(ValueError):
    """The selected area failed one of the read-only restore checks."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(REASONS[reason])


def _selection(minimum, maximum):
    if any(
        not isinstance(point, (list, tuple))
        or len(point) != 3
        or any(type(coordinate) is not int for coordinate in point)
        for point in (minimum, maximum)
    ):
        raise InspectionRefused("selection")
    if (
        any(lower > upper for lower, upper in zip(minimum, maximum, strict=True))
        or not 0 <= minimum[1] <= maximum[1] <= 255
        or any(
            abs(point[axis]) > MAX_COORDINATE
            for point in (minimum, maximum)
            for axis in (0, 2)
        )
    ):
        raise InspectionRefused("selection")
    first_x, last_x = minimum[0] // 16, maximum[0] // 16
    first_z, last_z = minimum[2] // 16, maximum[2] // 16
    chunks = (last_x - first_x + 1) * (last_z - first_z + 1)
    if chunks > MAX_CHUNKS:
        raise InspectionRefused("selection")
    regions = {}
    for chunk_z in range(first_z, last_z + 1):
        for chunk_x in range(first_x, last_x + 1):
            region = chunk_x // 32, chunk_z // 32
            index = chunk_x % 32 + (chunk_z % 32) * 32
            regions.setdefault(region, {})[index] = (chunk_x, chunk_z)
    blocks = math.prod(
        upper - lower + 1 for lower, upper in zip(minimum, maximum, strict=True)
    )
    return regions, blocks, chunks


def _level(raw, *, zero_air=False):
    root = nbt(raw)
    data = anvil.value(root, "Data", 10)
    if anvil.value(data, "DataVersion", 3) != anvil.DATA_VERSION:
        raise ValueError("Unreviewed level version")
    identity = tuple(
        anvil.value(data, field, kind)
        for field, kind in (
            ("RandomSeed", 4),
            ("LevelName", 8),
            ("generatorName", 8),
            ("generatorVersion", 3),
            ("generatorOptions", 8),
        )
    )
    fml = anvil.value(root, "FML", 10)
    rows = anvil.compounds(fml, "ModList")
    mods = {
        anvil.value(row, "ModId", 8): anvil.value(row, "ModVersion", 8) for row in rows
    }
    if len(mods) != len(rows) or not mods:
        raise ValueError("Ambiguous saved mods")
    ids = anvil.block_registry(root)
    if zero_air and ids.get(0) != "minecraft:air":
        raise ValueError("Partial sections require the standard air block ID")
    return data, identity, mods, anvil.value(fml, "Registries", 10)


def _check_levels(archive, world, minimum, maximum, *, zero_air=False):
    file = world / "level.dat"
    try:
        if (
            regular_file(file) > MAX_BYTES
            or archive.getinfo(f"{world.name}/level.dat").file_size > MAX_BYTES
        ):
            raise ValueError("Oversized level data")
        saved = archive.read(f"{world.name}/level.dat")
        with file.open("rb") as stream:
            current = stream.read(MAX_BYTES + 1)
        _, saved_identity, saved_mods, saved_registry = _level(saved, zero_air=zero_air)
        data, identity, mods, registry = _level(current, zero_air=zero_air)
    except OSError, ValueError, KeyError, zipfile.BadZipFile, zlib.error:
        raise InspectionRefused("format") from None
    if identity != saved_identity:
        raise InspectionRefused("world")
    if mods != saved_mods or registry != saved_registry:
        raise InspectionRefused("format")
    try:
        x, z, size = (
            anvil.value(data, key, 6)
            for key in ("BorderCenterX", "BorderCenterZ", "BorderSize")
        )
        lerp = anvil.value(data, "BorderSizeLerpTime", 4)
    except ValueError:
        raise InspectionRefused("border") from None
    if (
        lerp != 0
        or not all(math.isfinite(v) for v in (x, z, size))
        or not 1 <= size <= 60_000_000
        or any(
            minimum[axis] < center - size / 2 or maximum[axis] + 1 > center + size / 2
            for axis, center in ((0, x), (2, z))
        )
    ):
        raise InspectionRefused("border")
    return hashlib.sha256(current).hexdigest(), len(mods)


def _check_chunk(record):
    name, root, raw = record
    anvil.check_editable(name, root, raw)
    level = anvil.value(root, "Level", 10)
    anvil.sections(level)
    for field in ("TileEntities", "Entities"):
        anvil.compounds(level, field)
    return raw


def _check_coverage(archive, world, regions):
    current_chunks = hashlib.sha256()
    try:
        for (region_x, region_z), chunks in regions.items():
            relative = f"region/r.{region_x}.{region_z}.mca"
            entry = archive.getinfo(f"{world.name}/{relative}")
            local = anvil.Region(world / relative, world)
            with archive.open(entry) as incoming:
                historical = anvil.read_region_locations(incoming, entry.file_size)
                if (
                    not chunks.keys() <= historical.keys()
                    or not chunks.keys() <= local.locations.keys()
                ):
                    raise InspectionRefused("coverage")
                for index in sorted(chunks, key=lambda index: historical[index][0]):
                    _check_chunk(
                        anvil.read_chunk_record(
                            incoming, historical[index], chunks[index]
                        )
                    )
                    raw = _check_chunk(local.record(index))
                    current_chunks.update(hashlib.sha256(raw).digest())
    except OSError, ValueError, KeyError, zipfile.BadZipFile, zlib.error:
        raise InspectionRefused("coverage") from None
    return current_chunks.hexdigest()


def inspect(request, storage: Path, current: Path):
    """Compare a selected backup with a stopped save without writing either input."""
    minimum, maximum = request["minimum"], request["maximum"]
    regions, blocks, chunks = _selection(minimum, maximum)
    name = request["world"]
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        raise InspectionRefused("world")
    world = current / name
    try:
        _directory(world)
        _directory(storage)
        if current.samefile(storage) or {entry.name for entry in storage.iterdir()} != {
            "store"
        }:
            raise ValueError("Invalid backup storage")
        store = BackupStore(
            storage / "store",
            BackupPolicy(**request["policy"]),
            max_expanded_bytes=request["world_max_bytes"],
            path_policy="linux-server",
        )
        snapshot, manifest = store.readonly_snapshot(request["snapshot"])
    except OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, zlib.error:
        raise InspectionRefused("snapshot") from None
    if not all(path.startswith(name + "/") for path in manifest["files"]):
        raise InspectionRefused("world")
    with zipfile.ZipFile(snapshot) as archive:
        level_hash, mods = _check_levels(archive, world, minimum, maximum)
        chunks_hash = _check_coverage(archive, world, regions)
    return {
        "world": name,
        "dimension": 0,
        "minimum": list(minimum),
        "maximum": list(maximum),
        "blocks": blocks,
        "chunks": chunks,
        "data_version": anvil.DATA_VERSION,
        "saved_mods": mods,
        "snapshot": request["snapshot"],
        "archive_sha256": manifest["sha256"],
        "current_level_sha256": level_hash,
        "current_chunks_sha256": chunks_hash,
    }
