"""Two cold snapshots with changed blocks, light and armor stands."""

import pytest

from omk.backups.backup_store import BackupStore
from omk.shared.nbt import Tag
from omk.worlds import owner_restore_worker
from tests.fixtures.unit.worlds.incident_recovery import (
    chunk,
    compounds,
    region,
    stack,
    vector,
)
from tests.fixtures.unit.worlds.region_restore_inspection import (
    POLICY,
    publish_world,
    write_level,
)


def stand(x, y, z, identity):
    return {
        "id": Tag(8, "minecraft:armor_stand"),
        "UUIDMost": Tag(4, 170),
        "UUIDLeast": Tag(4, identity),
        "Pos": vector(x, y, z),
        "ArmorItems": compounds({}, {}, {}, stack(0, "minecraft:diamond_helmet")),
    }


def _section(y, states):
    blocks = bytearray(4096)
    data, add, add2 = (bytearray(2048) for _ in range(3))
    for (x, yy, z), (block, meta) in states.items():
        index = yy % 16 * 256 + z % 16 * 16 + x % 16
        blocks[index] = block & 255
        shift = 4 * (index % 2)
        data[index // 2] |= meta << shift
        add[index // 2] |= (block >> 8 & 15) << shift
        add2[index // 2] |= (block >> 12) << shift
    return {
        "Y": Tag(1, y),
        "Blocks": Tag(7, bytes(blocks)),
        "Data": Tag(7, bytes(data)),
        "Add": Tag(7, bytes(add)),
        "Add2": Tag(7, bytes(add2)),
        "BlockLight": Tag(7, bytes(2048)),
        "SkyLight": Tag(7, b"\xff" * 2048),
    }


def _chunk(x, historical):
    level = chunk(x, 0)
    if x == -2:
        states = {
            (-18, 97, 5): (0x1921, 7),
            (-17, 97, 5): (0x513F, 13) if historical else (3, 2),
            (-17, 101, 5): (1, 0) if historical else (41, 0),
        }
        low = {(-17, 94, 5): (1, 0) if historical else (10, 0)}
        teg = {
            "x": Tag(3, -17),
            "y": Tag(3, 97),
            "z": Tag(3, 5),
            "id": Tag(8, "fixture:machine"),
            "Items": compounds(stack(1 if historical else 2)),
        }
        level["TileEntities"] = compounds(teg)
        level["TileTicks"] = compounds({**teg, "t": Tag(3, 35 if historical else 47)})
        level["Entities"] = (
            compounds(stand(-16.5, 98.0, 5.5, 1))
            if historical
            else compounds(stand(-16.5, 98.0, 5.5, 2), stand(-16.5, 101.0, 5.5, 3))
        )
    else:
        states = {(-16, 98, 4): (1, 0) if historical else (10, 0)}
        low = {}
    heights = [0] * 256
    for sx, sy, sz in states | low:
        col = (sz % 16) * 16 + sx % 16
        heights[col] = max(heights[col], sy + 1)
    level.update(
        HeightMap=Tag(11, heights),
        Sections=compounds(_section(5, low), _section(6, states)),
        LastUpdate=Tag(4, 1000 if historical else 2000),
    )
    return level


@pytest.fixture
def cuboid_candidate(tmp_path, monkeypatch):
    old = tmp_path / "old"
    source = tmp_path / "current"
    target = tmp_path / "target"
    storage = tmp_path / "backups"
    for home, historical in ((source, False), (old, True)):
        world = home / "world"
        region(
            world / "region/r.-1.0.mca", _chunk(-2, historical), _chunk(-1, historical)
        )
        region(world / "DIM-1/region/r.0.0.mca", chunk(0, 0))
        write_level(world)
    for home in (source, target):
        home.mkdir(exist_ok=True)
        (home / "server.properties").write_text("level-name=world\n", encoding="utf-8")
    storage.mkdir()
    store = BackupStore.create(storage / "store", POLICY, path_policy="linux-server")
    archive = publish_world(store, old / "world", tmp_path / "old.zip")
    latest = publish_world(store, source / "world", tmp_path / "latest.zip")
    monkeypatch.setattr(owner_restore_worker.sys, "platform", "linux")
    return (
        {
            "action": "plan",
            "operation": "b" * 32,
            "world": "world",
            "snapshot": archive["id"],
            "region": [-17, 95, 4, -16, 100, 6],
            "include_entities": True,
            "world_max_bytes": 32 * 1024**2,
            "policy": vars(POLICY),
        },
        storage,
        target,
        source,
        latest["id"],
    )
