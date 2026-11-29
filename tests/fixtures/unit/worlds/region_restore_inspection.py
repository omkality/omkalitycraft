"""Archives and saved regions for the offline selection check."""

import zipfile

import pytest

from omk.backups.backup_store import BackupPolicy, BackupStore
from omk.backups.stopped_world_backup import inventory
from omk.shared.nbt import Tag
from omk.worlds import (
    forge112_regions as anvil,
    owner_restore_worker,
)
from tests.fixtures.unit.worlds.incident_recovery import chunk, compounds, region
from tests.fixtures.unit.worlds.resource_reset_inventory import encoded

POLICY = BackupPolicy(64 * 1024**2, 3, 32 * 1024**2, 1)


def publish_world(store, world, archive):
    files = inventory(world, world_name=world.name, path_policy="linux-server")
    with zipfile.ZipFile(archive, "w") as output:
        for name in sorted(files):
            output.write(world.parent / name, name)
    return store.publish(archive, files)


def write_level(world, *, seed=123, version=1343, mod_version="2.23.4", border=1024.0):
    level = {
        "Data": Tag(
            10,
            {
                "DataVersion": Tag(3, version),
                "RandomSeed": Tag(4, seed),
                "LevelName": Tag(8, world.name),
                "generatorName": Tag(8, "default"),
                "generatorVersion": Tag(3, 1),
                "generatorOptions": Tag(8, ""),
                "BorderCenterX": Tag(6, 0.0),
                "BorderCenterZ": Tag(6, 0.0),
                "BorderSize": Tag(6, border),
                "BorderSizeLerpTime": Tag(4, 0),
            },
        ),
        "FML": Tag(
            10,
            {
                "ModList": compounds(
                    {"ModId": Tag(8, "fixture"), "ModVersion": Tag(8, mod_version)}
                ),
                "Registries": Tag(
                    10,
                    {
                        "minecraft:blocks": Tag(
                            10,
                            {
                                "ids": compounds(
                                    {"V": Tag(3, 0), "K": Tag(8, "minecraft:air")}
                                )
                            },
                        )
                    },
                ),
            },
        ),
    }
    encoded(world / "level.dat", level)


@pytest.fixture
def region_inputs(tmp_path):
    historical = tmp_path / "historical" / "world"
    current = tmp_path / "current" / "world"
    for world in (historical, current):
        region(world / "region/r.-1.0.mca", chunk(-2, 0), chunk(-1, 0))
        # The same region coordinates in another dimension contain a different chunk.
        region(world / "DIM-1/region/r.-1.0.mca", chunk(-3, 0))
        write_level(world)
    storage = tmp_path / "backups"
    storage.mkdir()
    store = BackupStore.create(storage / "store", POLICY, path_policy="linux-server")
    snapshot = publish_world(store, historical, tmp_path / "archive.zip")
    request = {
        "action": "inspect-region",
        "world": "world",
        "snapshot": snapshot["id"],
        "minimum": [-17, 80, 4],
        "maximum": [-16, 83, 6],
        "world_max_bytes": 32 * 1024**2,
        "policy": vars(POLICY),
    }
    return request, storage, current, store.root / snapshot["id"] / "archive.zip"


@pytest.fixture
def region_candidate(region_inputs, monkeypatch):
    """Two verified checkpoints and an empty candidate with matching runtime."""
    request, storage, world, _ = region_inputs
    source = world.parent
    target = source.parent / "candidate"
    target.mkdir()
    for base in (source, target):
        (base / "server.properties").write_text("level-name=world\n", encoding="utf-8")
    current = anvil.Region(world / "region/r.-1.0.mca", world)
    replacements = []
    for index, tick in ((30, 17), (31, 42)):
        name, root, _ = current.record(index)
        root["Level"].value["LastUpdate"] = Tag(4, tick)
        replacements.append(current.replacement(index, name, root))
    anvil.RegionEdit(tuple(replacements)).apply(current.path)
    store = BackupStore(storage / "store", POLICY, path_policy="linux-server")
    latest = publish_world(store, world, source.parent / "latest.zip")
    monkeypatch.setattr(owner_restore_worker.sys, "platform", "linux")
    return (
        {
            **request,
            "operation": "a" * 32,
            "region": [-32, 0, -17, 15],
        },
        storage,
        target,
        source,
        latest["id"],
    )
