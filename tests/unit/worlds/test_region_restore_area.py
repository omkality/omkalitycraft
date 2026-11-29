import pytest

from omk.backups.stopped_world_backup import inventory
from omk.shared.nbt import Tag
from omk.worlds import (
    forge112_regions as anvil,
    owner_restore_worker as worker,
    region_restore_area as area,
    region_restore_chunks as chunks,
    region_restore_inspection as inspection,
)
from omk.worlds.region_restore_entities import Decorations
from tests.fixtures.unit.worlds.incident_recovery import chunk, compounds, region
from tests.fixtures.unit.worlds.region_restore_area import cuboid_candidate, stand

__all__ = ["cuboid_candidate"]


@pytest.mark.parametrize("include_entities", [True, False])
def test_restore_exact_cuboid_with_high_block_ids_and_optional_entities(
    cuboid_candidate, include_entities
):
    request, storage, target, source, latest = cuboid_candidate
    request["include_entities"] = include_entities
    args = (storage, target, source)
    limits = {"world_name": "world", "path_policy": "linux-server"}
    before = inventory(source / "world", **limits)
    plan = worker.execute(request, *args)
    assert plan["current_snapshot"] == latest
    assert plan["region"] == {
        "dimension": 0,
        "minimum": [-17, 95, 4],
        "maximum": [-16, 100, 6],
        "chunks": 2,
        "blocks": 36,
        "changed_chunks": 2,
        "include_entities": include_entities,
        "restored_entities": int(include_entities),
        "replaced_entities": int(include_entities),
    }
    request["expected"] = plan
    result = worker.execute({**request, "action": "apply"}, *args)
    assert result == worker.execute({**request, "action": "verify"}, *args)
    assert not result["promoted"]
    assert inventory(source / "world", **limits) == before
    world = target / "world"
    assert (world / "DIM-1/region/r.0.0.mca").read_bytes() == (
        source / "world/DIM-1/region/r.0.0.mca"
    ).read_bytes()
    saved = anvil.Region(world / "region/r.-1.0.mca", world)
    left, right = saved.chunk(30), saved.chunk(31)
    sections = anvil.sections(left)
    assert anvil.block_id(sections, -17, 97, 5) == 0x513F
    assert anvil.block_id(sections, -18, 97, 5) == 0x1921
    assert sections[6]["Data"].value[(256 + 5 * 16 + 15) // 2] == 0xD7
    assert anvil.block_id(sections, -17, 101, 5) == 41
    assert anvil.block_id(sections, -17, 94, 5) == 10
    assert anvil.block_id(anvil.sections(right), -16, 98, 4) == 1
    assert left["LastUpdate"].value == 2000
    assert anvil.compounds(left, "TileTicks")[0]["t"] == Tag(3, 35)
    items = anvil.compounds(anvil.compounds(left, "TileEntities")[0], "Items")
    assert items[0]["Slot"] == Tag(1, 1)
    entities = {row["UUIDLeast"].value for row in anvil.compounds(left, "Entities")}
    assert entities == ({1, 3} if include_entities else {2, 3})


def test_interrupted_cuboid_cannot_be_verified_or_reused(cuboid_candidate, monkeypatch):
    request, storage, target, source, _ = cuboid_candidate
    args = (storage, target, source)
    limits = {"world_name": "world", "path_policy": "linux-server"}
    before = inventory(source / "world", **limits)
    request["expected"] = worker.execute(request, *args)
    write = chunks.RegionRewrite.apply

    def break_after_write(self, path):
        write(self, path)
        raise OSError("Interrupted before receipt")

    monkeypatch.setattr(chunks.RegionRewrite, "apply", break_after_write)
    with pytest.raises(OSError, match="Interrupted"):
        worker.execute({**request, "action": "apply"}, *args)
    with pytest.raises(ValueError):
        worker.execute({**request, "action": "verify"}, *args)
    with pytest.raises(ValueError):
        worker.execute({**request, "action": "apply"}, *args)
    assert inventory(source / "world", **limits) == before


def test_refuses_copying_a_stand_now_present_outside_area(tmp_path):
    old = {"Entities": compounds(stand(3.5, 20.0, 3.5, 1))}
    new = {"Entities": compounds()}
    nether = chunk(0, 0)
    nether["Entities"] = compounds(stand(3.5, 20.0, 3.5, 1))
    region(tmp_path / "DIM-1/region/r.0.0.mca", nether)
    entities = Decorations(True, [3, 19, 3], [4, 21, 4])
    entities.merge(new, old, (0, 0))
    with pytest.raises(inspection.InspectionRefused) as error:
        entities.verify(tmp_path)
    assert error.value.reason == "entity_conflict"


@pytest.mark.parametrize(
    ("entity_type", "reason"),
    [
        ("minecraft:item", "entity_type"),
        ("minecraft:item_frame", "entity_boundary"),
    ],
)
def test_refuses_unsupported_entities_and_cross_boundary_attachments(
    entity_type, reason
):
    row = stand(3.5, 20.0, 3.5, 1)
    row["id"] = Tag(8, entity_type)
    if entity_type == "minecraft:item_frame":
        row.update(TileX=Tag(3, 2), TileY=Tag(3, 20), TileZ=Tag(3, 3))
    entities = Decorations(True, [3, 19, 3], [4, 21, 4])
    with pytest.raises(inspection.InspectionRefused) as error:
        entities.merge({"Entities": compounds()}, {"Entities": compounds(row)}, (0, 0))
    assert error.value.reason == reason


def test_rejects_incompatible_light_in_outside_neighbor():
    heightmap = Tag(11, [0] * 256)
    current = area.Lighting({"HeightMap": heightmap, "LightPopulated": Tag(1, 1)}, {})
    # The only different light sample is below the neighbor's roof.
    outside = area.Lighting(
        {
            "HeightMap": Tag(11, [0] * 16 + [100] + [0] * 239),
            "LightPopulated": Tag(1, 1),
        },
        {},
    )

    def nearby(cx, _):
        return (current, outside) if cx == 1 else (current, current)

    with pytest.raises(inspection.InspectionRefused) as error:
        area.check_lighting(nearby, [14, 90, 1], [15, 91, 1])
    assert error.value.reason == "lighting"
