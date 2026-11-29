"""Prepare region replacements on an isolated Forge overworld save."""

import hashlib
import os
import zipfile
import zlib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from omk.worlds import (
    forge112_regions as anvil,
    region_restore_area as area,
    region_restore_inspection as inspection,
)
from omk.worlds.region_restore_entities import Decorations


def bounds(region):
    """Accept inclusive whole-chunk XZ bounds or a full XYZ cuboid."""
    if isinstance(region, (list, tuple)) and len(region) == 6:
        minimum, maximum = list(region[:3]), list(region[3:])
        inspection._selection(minimum, maximum)
        return minimum, maximum
    if (
        not isinstance(region, (list, tuple))
        or len(region) != 4
        or any(type(value) is not int for value in region)
        or region[0] % 16 != 0
        or region[1] % 16 != 0
        or region[2] % 16 != 15
        or region[3] % 16 != 15
    ):
        raise inspection.InspectionRefused("whole_chunks")
    return [region[0], 0, region[1]], [region[2], 255, region[3]]


@dataclass(frozen=True)
class RegionRewrite:
    """Replace selected location entries and append the verified archived chunks."""

    header: bytes
    original_size: int
    restored_chunks: tuple[bytes, ...]

    def record(self, path: Path, size: int):
        """Hash the expected candidate file without writing to the source."""
        if size != self.original_size:
            raise ValueError("Region size changed after inspection")
        digest = hashlib.sha256(self.header)
        with path.open("rb") as source:
            source.seek(anvil.SECTOR)
            while data := source.read(1024**2):
                digest.update(data)
            if source.tell() != size:
                raise ValueError("Region changed while hashing")
        for data in self.restored_chunks:
            digest.update(data)
        return {
            "bytes": size + sum(map(len, self.restored_chunks)),
            "sha256": digest.hexdigest(),
        }

    def apply(self, path: Path):
        """Write only to a copy whose complete original file was verified."""
        with path.open("r+b") as target:
            if target.seek(0, os.SEEK_END) != self.original_size:
                raise ValueError("Candidate region size does not match the source")
            for data in self.restored_chunks:
                target.write(data)
            target.seek(0)
            target.write(self.header)
            target.flush()
            os.fsync(target.fileno())


def _verify_chunk(record):
    raw = inspection._check_chunk(record)
    level = anvil.value(record[1], "Level", 10)
    if anvil.compounds(level, "Entities"):
        raise inspection.InspectionRefused("entities")
    return raw


def _whole_chunk(incoming, location, original, historical):
    if _verify_chunk(historical) == _verify_chunk(original):
        return None
    sector, count = location
    incoming.seek(sector * anvil.SECTOR)
    data = incoming.read(count * anvil.SECTOR)
    if len(data) != count * anvil.SECTOR:
        raise ValueError("Incomplete archived chunk sector")
    return data


@dataclass
class Cuboid:
    """Collect terrain and entity consistency checks before writing anything."""

    entities: Decorations
    terrain_changed: bool = False

    def edit(self, original, historical, chunk):
        minimum, maximum = self.entities.minimum, self.entities.maximum
        current, archived, changed = area.merge(
            original, historical, chunk, minimum, maximum
        )
        self.terrain_changed |= changed
        self.entities.merge(current, archived, chunk)
        payload = anvil.encode_chunk(*original[:2], original=original[2])
        if payload is None:
            return None
        remainder = len(payload) % anvil.SECTOR
        return payload + (b"\0" * (anvil.SECTOR - remainder) if remainder else b"")

    def verify(self, archive, world):
        if self.terrain_changed:
            minimum, maximum = self.entities.minimum, self.entities.maximum

            @cache
            def lighting(x, z):
                relative = f"region/r.{x // 32}.{z // 32}.mca"
                index = x % 32 + 32 * (z % 32)
                entry = archive.getinfo(f"{world.name}/{relative}")
                local = anvil.Region(world / relative, world)
                with archive.open(entry) as incoming:
                    locations = anvil.read_region_locations(incoming, entry.file_size)
                    _, root, _ = anvil.read_chunk_record(
                        incoming, locations[index], (x, z)
                    )
                old = anvil.value(root, "Level", 10)
                current = local.chunk(index)
                return tuple(
                    area.Lighting(record, anvil.sections(record))
                    for record in (current, old)
                )

            area.check_lighting(lighting, minimum, maximum)
        self.entities.verify(world)


def _rewrite(archive, entry, local, chunks, cuboid):
    with local.path.open("rb") as source:
        new_header = bytearray(source.read(anvil.SECTOR))
    if len(new_header) != anvil.SECTOR:
        raise ValueError("Region location table changed")
    following_sector = local.size // anvil.SECTOR
    payloads = []
    with archive.open(entry) as incoming:
        historical = anvil.read_region_locations(incoming, entry.file_size)
        for index in sorted(chunks, key=lambda index: historical[index][0]):
            location = historical[index]
            original = local.record(index)
            restored = anvil.read_chunk_record(incoming, location, chunks[index])
            data = (
                _whole_chunk(incoming, location, original, restored)
                if cuboid is None
                else cuboid.edit(original, restored, chunks[index])
            )
            if data is None:
                continue
            count = len(data) // anvil.SECTOR
            if count > 255:
                raise inspection.InspectionRefused("size")
            address = (following_sector << 8) | count
            new_header[index * 4 : index * 4 + 4] = address.to_bytes(4, "big")
            following_sector += count
            if following_sector * anvil.SECTOR > 1024**3:
                raise inspection.InspectionRefused("size")
            payloads.append(data)
    return RegionRewrite(bytes(new_header), local.size, tuple(payloads))


def prepare(snapshot: Path, world: Path, region, *, include_entities=False):
    """Compare checked sources and prepare only the selected overworld regions."""
    minimum, maximum = bounds(region)
    regions, blocks, chunks = inspection._selection(minimum, maximum)
    cuboid = (
        Cuboid(Decorations(include_entities, minimum, maximum))
        if len(region) == 6
        else None
    )
    if type(include_entities) is not bool or (include_entities and cuboid is None):
        raise inspection.InspectionRefused("entities_selection")
    edits = {}
    with zipfile.ZipFile(snapshot) as archive:
        inspection._check_levels(
            archive, world, minimum, maximum, zero_air=cuboid is not None
        )
        try:
            for (x, z), cells in regions.items():
                relative = f"region/r.{x}.{z}.mca"
                name = f"{world.name}/{relative}"
                local = anvil.Region(world / relative, world)
                update = _rewrite(archive, archive.getinfo(name), local, cells, cuboid)
                if update.restored_chunks:
                    edits[name] = update
            if cuboid is not None:
                cuboid.verify(archive, world)
        except inspection.InspectionRefused:
            raise
        except OSError, ValueError, KeyError, zipfile.BadZipFile, zlib.error:
            raise inspection.InspectionRefused("coverage") from None
    summary = {
        "dimension": 0,
        "minimum": minimum,
        "maximum": maximum,
        "blocks": blocks,
        "chunks": chunks,
        "changed_chunks": sum(len(edit.restored_chunks) for edit in edits.values()),
    }
    if cuboid is not None:
        summary.update(
            include_entities=include_entities,
            restored_entities=len(cuboid.entities.restored),
            replaced_entities=len(cuboid.entities.replaced),
        )
    return edits, summary
