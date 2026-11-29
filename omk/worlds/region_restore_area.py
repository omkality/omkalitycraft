"""Splice a cuboid from two compatible Forge 1.12.2 chunk saves."""

from itertools import product

from omk.shared.nbt import Tag, write_nbt
from omk.worlds import (
    forge112_regions as anvil,
    region_restore_inspection as inspection,
)
from omk.worlds.region_restore_entities import inside

BLOCK_FIELDS = ("Blocks", "Data", "Add", "Add2")
LIGHT_FIELDS = ("BlockLight", "SkyLight")
SECTION_FIELDS = ("Y", *BLOCK_FIELDS, *LIGHT_FIELDS)
EMPTY_BLOCKS = bytes(4096)
EMPTY_NIBBLES = bytes(2048)


def _nibble(data, index):
    return (data[index // 2] >> (4 * (index % 2))) & 15


def _replace(data, source, index):
    offset, shift = index // 2, 4 * (index % 2)
    data[offset] = (data[offset] & ~(15 << shift)) | (source[offset] & (15 << shift))


class Lighting:
    """Use Forge's implicit light values for absent overworld sections."""

    def __init__(self, level, sections):
        self.heights = anvil.value(level, "HeightMap", 11)
        self.arrays = {
            y: tuple(anvil.value(row, key, 7) for key in LIGHT_FIELDS)
            for y, row in sections.items()
        }
        if (
            len(self.heights) != 256
            or any(not 0 <= value <= 256 for value in self.heights)
            or any(len(data) != 2048 for pair in self.arrays.values() for data in pair)
        ):
            raise inspection.InspectionRefused("lighting")
        self.ready = anvil.value(level, "LightPopulated", 1) == 1

    def section(self, y):
        if y in self.arrays:
            return self.arrays[y]
        sky = bytes(
            (15 if height >= self.heights[col] else 0)
            | (240 if height >= self.heights[col + 1] else 0)
            for height in range(16 * y, 16 * y + 16)
            for col in range(0, 256, 2)
        )
        return EMPTY_NIBBLES, sky

    def at(self, x, y, z):
        col = (z % 16) * 16 + x % 16
        pair = self.arrays.get(y // 16)
        if pair is None:
            return 0, 15 if y >= self.heights[col] else 0
        index = (y % 16) * 256 + col
        return tuple(_nibble(data, index) for data in pair)


def _field(section, name):
    if section is not None and name in section:
        return section[name].value
    return EMPTY_BLOCKS if name == "Blocks" else EMPTY_NIBBLES


def _splice(section, archive, lights, indices, columns):
    result = dict(section or {"Y": archive["Y"]})
    keys = set(result) | set(archive or ())
    for key in keys.difference(SECTION_FIELDS):
        if section is None or archive is None or section.get(key) != archive.get(key):
            raise inspection.InspectionRefused("section_fields")
    updated = False
    for key in (*BLOCK_FIELDS, *LIGHT_FIELDS):
        if key in LIGHT_FIELDS:
            original, old = lights[key]
        else:
            original, old = _field(section, key), _field(archive, key)
        mixed = bytearray(original)
        if original != old:
            for index in indices:
                if key == "Blocks":
                    changed = original[index] != old[index]
                    mixed[index] = old[index]
                else:
                    changed = _nibble(original, index) != _nibble(old, index)
                    _replace(mixed, old, index)
                if changed and key in BLOCK_FIELDS:
                    columns.add(index % 256)
                updated = updated or changed
        if key not in ("Add", "Add2") or key in result or any(mixed):
            result[key] = Tag(7, bytes(mixed))
    return result if updated else section


def _height(current, archived, light, old_light, col, y_min, y_max):
    # A saved height proves which top block was opaque. The numeric ID alone
    # cannot establish opacity for modded blocks lower in the column.
    height, old_height = light.heights[col], old_light.heights[col]
    x, z = col % 16, col // 16
    for y in range(max(height, old_height) - 1, -1, -1):
        selected = y_min <= y <= y_max
        top = old_height if selected else height
        if y >= top:
            continue
        if y == top - 1:
            return top
        if anvil.block_id(archived if selected else current, x, y, z) not in (None, 0):
            raise inspection.InspectionRefused("heightmap")
    return 0


def _coordinates(row, chunk):
    x, y, z = (anvil.value(row, key, 3) for key in ("x", "y", "z"))
    if not 0 <= y <= 255 or (x // 16, z // 16) != chunk:
        raise ValueError("Saved block object is outside its chunk")
    return x, y, z


def _compounds(rows):
    return Tag(9, (10, [Tag(10, row) for row in rows]))


def _objects(level, field, chunk):
    rows = anvil.compounds(level, field) if field in level else []
    positions = [_coordinates(row, chunk) for row in rows]
    if field == "TileEntities" and len(positions) != len(set(positions)):
        raise ValueError("Duplicate saved block entity")
    return list(zip(rows, positions, strict=True))


def _merge_rows(level, old, field, chunk, minimum, maximum):
    current = _objects(level, field, chunk)
    historical = _objects(old, field, chunk)
    before = [entry for entry in current if inside(entry[1], minimum, maximum)]
    after = [entry for entry in historical if inside(entry[1], minimum, maximum)]
    if before == after:
        return set()
    outside = [row for row, pos in current if not inside(pos, minimum, maximum)]
    level[field] = _compounds(outside + [row for row, _ in after])
    return {(z % 16) * 16 + x % 16 for _, (x, _, z) in before + after}


def merge(current, archived, chunk, minimum, maximum):
    """Keep the latest chunk metadata and splice only the selected positions."""
    name, root, raw = current
    inspection._check_chunk(current)
    inspection._check_chunk(archived)
    level = anvil.value(root, "Level", 10)
    old = anvil.value(archived[1], "Level", 10)
    if any(anvil.value(chunk, "TerrainPopulated", 1) != 1 for chunk in (level, old)):
        raise inspection.InspectionRefused("terrain")
    sections, old_sections = anvil.sections(level), anvil.sections(old)
    light, old_light = Lighting(level, sections), Lighting(old, old_sections)
    x, z = (16 * value for value in chunk)
    xs = range(max(0, minimum[0] - x), min(16, maximum[0] - x + 1))
    zs = range(max(0, minimum[2] - z), min(16, maximum[2] - z + 1))
    bottom, top = minimum[1], maximum[1]
    changed = set()
    mixed = dict(sections)
    for y in sorted(sections.keys() | old_sections.keys()):
        heights = range(max(0, bottom - 16 * y), min(16, top - 16 * y + 1))
        if not heights:
            continue
        indices = [yy * 256 + zz * 16 + xx for yy, zz, xx in product(heights, zs, xs)]
        lights = dict(
            zip(
                LIGHT_FIELDS,
                zip(light.section(y), old_light.section(y), strict=True),
                strict=True,
            )
        )
        spliced = _splice(
            sections.get(y), old_sections.get(y), lights, indices, changed
        )
        if spliced is not None:
            mixed[y] = spliced
    if mixed != sections:
        level["Sections"] = _compounds(mixed[y] for y in sorted(mixed))
    changed.update(_merge_rows(level, old, "TileEntities", chunk, minimum, maximum))
    _merge_rows(level, old, "TileTicks", chunk, minimum, maximum)
    heights = list(light.heights)
    for col in changed:
        heights[col] = _height(
            sections, old_sections, light, old_light, col, bottom, top
        )
    if heights != light.heights:
        level["HeightMap"] = Tag(11, heights)
    terrain_changed = write_nbt(name, root) != raw
    return level, old, terrain_changed


def _faces(minimum, maximum, offset):
    for axis in range(3):
        ranges = [
            range(low, high + 1) for low, high in zip(minimum, maximum, strict=True)
        ]
        ranges[axis] = (minimum[axis] - offset, maximum[axis] + offset)
        yield from product(*ranges)


def check_lighting(read, minimum, maximum):
    """Prove that copied light still agrees with the current save at the seam."""
    for offset in (0, 1):
        for x, y, z in _faces(minimum, maximum, offset):
            if not 0 <= y <= 255:
                continue
            current, archived = read(x // 16, z // 16)
            if not (current.ready and archived.ready) or current.at(
                x, y, z
            ) != archived.at(x, y, z):
                raise inspection.InspectionRefused("lighting")
