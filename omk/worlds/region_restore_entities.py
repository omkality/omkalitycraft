"""Restore independent decorations and keep identities outside the selection."""

import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from omk.shared.nbt import Tag
from omk.worlds import (
    forge112_regions as anvil,
    region_restore_inspection as inspection,
)
from omk.worlds.incident_players import _identity, coordinates

LINKS = {"Riding", "RootVehicle", "Leash", "Owner", "OwnerUUID"}


def inside(position, minimum, maximum):
    """Test a block or an entity origin against inclusive block coordinates."""
    return all(
        low <= value < high + 1
        for value, low, high in zip(position, minimum, maximum, strict=True)
    )


def _passengers(row):
    return anvil.compounds(row, "Passengers") if "Passengers" in row else ()


def _membership(row, minimum, maximum):
    position = coordinates(row)
    selected = inside(position, minimum, maximum)
    keys = ("TileX", "TileY", "TileZ")
    if any(key in row for key in keys):
        anchor = tuple(anvil.value(row, key, 3) for key in keys)
        if selected != inside(anchor, minimum, maximum):
            raise inspection.InspectionRefused("entity_boundary")
    if any(
        _membership(child, minimum, maximum) != selected for child in _passengers(row)
    ):
        raise inspection.InspectionRefused("entity_boundary")
    return selected


def _selected(rows, chunk, minimum, maximum):
    selected = {}
    for row in rows:
        if not _membership(row, minimum, maximum):
            continue
        x, _, z = coordinates(row)
        if (math.floor(x) // 16, math.floor(z) // 16) != chunk:
            raise inspection.InspectionRefused("entity_boundary")
        if (
            anvil.value(row, "id", 8) != "minecraft:armor_stand"
            or row.keys() & LINKS
            or _passengers(row)
            or ("Leashed" in row and anvil.value(row, "Leashed", 1))
        ):
            raise inspection.InspectionRefused("entity_type")
        uid = _identity(row)
        if uid in selected:
            raise inspection.InspectionRefused("entity_conflict")
        selected[uid] = row
    return selected


def _identities(rows, wanted, counts):
    for row in rows:
        if {"UUIDMost", "UUIDLeast"} <= row.keys():
            uid = _identity(row)
            if uid in wanted:
                counts[uid] += 1
        _identities(_passengers(row), wanted, counts)


@dataclass
class Decorations:
    """Track UUIDs across the cuboid so a moved decoration cannot be duplicated."""

    enabled: bool
    minimum: list[int]
    maximum: list[int]
    restored: set[UUID] = field(default_factory=set)
    replaced: set[UUID] = field(default_factory=set)

    def merge(self, current, archived, chunk):
        """Copy checked decorations inside the selection and preserve outsiders."""
        if not self.enabled:
            return
        existing = anvil.compounds(current, "Entities")
        before = _selected(existing, chunk, self.minimum, self.maximum)
        after = _selected(
            anvil.compounds(archived, "Entities"), chunk, self.minimum, self.maximum
        )
        if self.replaced.intersection(before) or self.restored.intersection(after):
            raise inspection.InspectionRefused("entity_conflict")
        self.replaced.update(before)
        self.restored.update(after)
        if before == after:
            return
        rows = [
            row
            for row in existing
            if not inside(coordinates(row), self.minimum, self.maximum)
        ]
        rows.extend(after.values())
        current["Entities"] = Tag(9, (10, [Tag(10, row) for row in rows]))

    def verify(self, world: Path):
        """Find conflicting saved identities in the current copy, including other dimensions."""
        if not self.restored:
            return
        counts = Counter()
        for path in sorted(world.rglob("r.*.*.mca")):
            if path.parent.name != "region":
                continue
            region = anvil.Region(path, world)
            for index in sorted(region.locations, key=region.locations.get):
                _identities(
                    anvil.compounds(region.chunk(index), "Entities"),
                    self.restored,
                    counts,
                )
                if any(count > (uid in self.replaced) for uid, count in counts.items()):
                    raise inspection.InspectionRefused("entity_conflict")
