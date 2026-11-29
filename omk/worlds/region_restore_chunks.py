"""Prepare full-chunk overworld replacements on an isolated Forge save."""

import hashlib
import os
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from omk.worlds import (
    forge112_regions as anvil,
    region_restore_inspection as inspection,
)


def bounds(region):
    """Validate inclusive block coordinates of full chunks without widening them."""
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


def _rewrite(archive, entry, local, chunks):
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
            original = _verify_chunk(local.record(index))
            restored = _verify_chunk(
                anvil.read_chunk_record(incoming, location, chunks[index])
            )
            if restored == original:
                continue
            sector, count = location
            incoming.seek(sector * anvil.SECTOR)
            data = incoming.read(count * anvil.SECTOR)
            if len(data) != count * anvil.SECTOR:
                raise ValueError("Incomplete archived chunk sector")
            address = (following_sector << 8) | count
            new_header[index * 4 : index * 4 + 4] = address.to_bytes(4, "big")
            following_sector += count
            if following_sector * anvil.SECTOR > 1024**3:
                raise inspection.InspectionRefused("size")
            payloads.append(data)
    return RegionRewrite(bytes(new_header), local.size, tuple(payloads))


def prepare(snapshot: Path, world: Path, region):
    """Compare checked sources and prepare only the selected overworld regions."""
    minimum, maximum = bounds(region)
    regions, blocks, chunks = inspection._selection(minimum, maximum)
    edits = {}
    with zipfile.ZipFile(snapshot) as archive:
        inspection._check_levels(archive, world, minimum, maximum)
        for (x, z), cells in regions.items():
            relative = f"region/r.{x}.{z}.mca"
            name = f"{world.name}/{relative}"
            try:
                local = anvil.Region(world / relative, world)
                update = _rewrite(archive, archive.getinfo(name), local, cells)
            except inspection.InspectionRefused:
                raise
            except OSError, ValueError, KeyError, zipfile.BadZipFile, zlib.error:
                raise inspection.InspectionRefused("coverage") from None
            if update.restored_chunks:
                edits[name] = update
    return edits, {
        "dimension": 0,
        "minimum": minimum,
        "maximum": maximum,
        "blocks": blocks,
        "chunks": chunks,
        "changed_chunks": sum(len(edit.restored_chunks) for edit in edits.values()),
    }
