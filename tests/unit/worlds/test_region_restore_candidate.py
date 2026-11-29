import pytest

from omk.backups.backup_store import BackupStore
from omk.backups.stopped_world_backup import inventory as world_inventory
from omk.shared.nbt import Tag
from omk.worlds import (
    forge112_regions as anvil,
    incident_recovery,
    owner_restore_worker as worker,
    region_restore_chunks,
)
from tests.fixtures.unit.worlds.incident_recovery import compounds
from tests.fixtures.unit.worlds.region_restore_inspection import (
    POLICY,
    publish_world,
    region_candidate,
    region_inputs,
)

__all__ = ["region_candidate", "region_inputs"]


def inventory(world):
    return world_inventory(world, world_name=world.name, path_policy="linux-server")


def test_staged_region_restores_one_chunk_and_preserves_neighbor(region_candidate):
    request, storage, target, source, latest = region_candidate
    current = inventory(source / "world")
    expected = worker.execute({**request, "action": "plan"}, storage, target, source)
    assert expected["current_snapshot"] == latest
    assert expected["region"] == {
        "dimension": 0,
        "minimum": [-32, 0, 0],
        "maximum": [-17, 255, 15],
        "blocks": 65536,
        "chunks": 1,
        "changed_chunks": 1,
    }
    assert not (target / "world").exists()
    request["expected"] = expected
    result = worker.execute({**request, "action": "apply"}, storage, target, source)
    assert result["staged"] and not result["promoted"]
    assert result == worker.execute(
        {**request, "action": "verify"}, storage, target, source
    )
    world = target / "world"
    output = inventory(world)
    assert {key for key in output if output[key] != current[key]} == {
        "world/region/r.-1.0.mca"
    }
    region = anvil.Region(world / "region/r.-1.0.mca", world)
    assert "LastUpdate" not in region.chunk(30)
    assert anvil.value(region.chunk(31), "LastUpdate", 4) == 42
    assert inventory(source / "world") == current


def test_incomplete_region_copy_is_unverifiable_and_cannot_be_reapplied(
    region_candidate, monkeypatch
):
    request, storage, target, source, _ = region_candidate
    current = inventory(source / "world")
    request["expected"] = worker.execute(
        {**request, "action": "plan"}, storage, target, source
    )

    def fail(*_):
        raise OSError("interrupted candidate write")

    with monkeypatch.context() as patch:
        patch.setattr(region_restore_chunks.RegionRewrite, "apply", fail)
        with pytest.raises(OSError, match="interrupted"):
            worker.execute({**request, "action": "apply"}, storage, target, source)
    assert (target / incident_recovery.PLAN).exists()
    assert not (target / incident_recovery.DONE).exists()
    with pytest.raises(ValueError, match="already attempted"):
        worker.execute({**request, "action": "apply"}, storage, target, source)
    with pytest.raises(ValueError, match="candidate differs"):
        worker.execute({**request, "action": "verify"}, storage, target, source)
    assert inventory(source / "world") == current


def test_region_with_saved_entities_is_refused_before_creating_candidate(
    region_candidate,
):
    request, storage, target, source, _ = region_candidate
    world = source / "world"
    region = anvil.Region(world / "region/r.-1.0.mca", world)
    name, root, _ = region.record(30)
    root["Level"].value["Entities"] = compounds({"id": Tag(8, "minecraft:item")})
    anvil.RegionEdit((region.replacement(30, name, root),)).apply(region.path)
    store = BackupStore(storage / "store", POLICY, path_policy="linux-server")
    publish_world(store, world, source.parent / "with-entity.zip")

    with pytest.raises(ValueError, match="contains saved entities"):
        worker.execute({**request, "action": "plan"}, storage, target, source)
    assert not (target / "world").exists()
