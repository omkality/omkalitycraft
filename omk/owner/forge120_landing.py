"""Read the saved CTE2 spawn surface using the supported Forge Anvil layout."""

import math
from functools import cache

from omk.owner.admin import AdminError
from omk.owner.reset_playerdata import compressed_nbt
from omk.shared.fs import regular
from omk.worlds.forge112_regions import (
    compounds,
    read_chunk_payload,
    read_region_locations,
    value,
)

AIR = {"minecraft:air", "minecraft:cave_air", "minecraft:void_air"}
FLOOR = {
    "minecraft:grass_block",
    "minecraft:dirt",
    "minecraft:stone",
    "minecraft:cobblestone",
    "minecraft:sandstone",
    "minecraft:deepslate",
    "minecraft:bedrock",
    "minecraft:stone_bricks",
    "minecraft:oak_planks",
    "minecraft:spruce_planks",
}


def _palette(states):
    kind, entries = value(states, "palette", 9)
    if kind == 8:
        return [entry.value for entry in entries]
    if kind == 10:
        return [
            value(
                entry.value,
                next((key for key in ("Name", "id", "") if key in entry.value), ""),
                8,
            )
            for entry in entries
        ]
    raise ValueError("Invalid modern Anvil block palette")


def _chunk(world, cx, cz):
    path = world / "region" / f"r.{cx // 32}.{cz // 32}.mca"
    if not path.exists() and not path.is_symlink():
        return {}
    if not regular(path, world):
        raise ValueError("Invalid Forge region path")
    with path.open("rb") as source:
        offset = read_region_locations(source, path.stat().st_size).get(
            cx % 32 + 32 * (cz % 32)
        )
        if offset is None:
            return {}
        _, root, _ = read_chunk_payload(source, offset)
    if (value(root, "xPos", 3), value(root, "zPos", 3)) != (cx, cz) or value(
        root, "Status", 8
    ).removeprefix("minecraft:") != "full":
        raise ValueError("Unsupported Forge landing chunk")
    sections = {}
    for section in compounds(root, "sections"):
        if "block_states" not in section:
            continue
        states = value(section, "block_states", 10)
        palette = _palette(states)
        if not palette or len(palette) > 4096:
            raise ValueError("Invalid Forge block palette")
        words = value(states, "data", 12) if len(palette) > 1 else ()
        bits = max(4, (len(palette) - 1).bit_length())
        if words and len(words) != math.ceil(4096 / (64 // bits)):
            raise ValueError("Invalid Forge block palette indices")
        sections[value(section, "Y", 1)] = palette, words, bits
    return sections


def _block(sections, x, y, z):
    section = sections.get(y // 16)
    if section is None:
        return None
    palette, words, bits = section
    if len(palette) == 1:
        return palette[0]
    index = ((y % 16) * 16 + z % 16) * 16 + x % 16
    word, packed = divmod(index, 64 // bits)
    return palette[(words[word] >> (packed * bits)) & ((1 << bits) - 1)]


def _select(world):
    _, root = compressed_nbt(world / "level.dat", world, max_bytes=16 * 1024**2)
    data = value(root, "Data", 10)
    sx, sy, sz = [value(data, f"Spawn{axis}", 3) for axis in "XYZ"]
    bx, bz, width = [
        value(data, key, 6) for key in ("BorderCenterX", "BorderCenterZ", "BorderSize")
    ]
    if value(data, "BorderSizeLerpTime", 4) != 0:
        raise ValueError("The world border is moving")
    return find_surface(world, (sx, sy, sz), (bx, bz, width))


def find_surface(terrain, spawn, border):
    """Read a dry, solid and unobstructed landing from modern Anvil terrain."""
    sx, sy, sz = spawn
    bx, bz, width = border
    if (
        max(abs(sx), abs(sz)) > 29_999_900
        or not -64 <= sy <= 319
        or not all(math.isfinite(x) for x in (bx, bz, width))
        or not 1 <= width <= 60_000_000
    ):
        raise ValueError("Unsupported world spawn or border")
    chunk = cache(lambda cx, cz: _chunk(terrain, cx, cz))
    heights = sorted(range(-63, 319), key=lambda y: abs(y - sy))
    for distance in range(13):
        for dx in range(-distance, distance + 1):
            for dz in range(-distance, distance + 1):
                if max(abs(dx), abs(dz)) != distance:
                    continue
                x, z = sx + dx, sz + dz
                if max(abs(x + 0.5 - bx), abs(z + 0.5 - bz)) + 1 >= width / 2:
                    continue
                sections = chunk(x >> 4, z >> 4)
                if not sections:
                    continue
                for y in heights:
                    floor = _block(sections, x, y - 1, z)
                    if floor in FLOOR and all(
                        _block(sections, x, yy, z) in AIR for yy in (y, y + 1)
                    ):
                        return x, y, z
    raise ValueError("No dry supported landing in the saved spawn area")


def select(world):
    """Return a dry, solid, unobstructed landing inside the protected spawn."""
    try:
        return _select(world)
    except OSError, ValueError, IndexError:
        raise AdminError(
            "CTE2 не подтвердил безопасную точку переноса. Вайп отменён."
        ) from None
