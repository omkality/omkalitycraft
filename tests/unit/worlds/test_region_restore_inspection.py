import hashlib

import pytest

from omk.backups.stopped_world_backup import inventory
from omk.worlds.region_restore_inspection import InspectionRefused, inspect
from tests.fixtures.unit.worlds.region_restore_inspection import (
    region_inputs,
    write_level,
)

__all__ = ["region_inputs"]


def test_checks_multichunk_selection_and_source_hashes_without_writing(region_inputs):
    request, storage, current, snapshot = region_inputs
    before = inventory(current, world_name="world", path_policy="linux-server")
    archive_hash = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    result = inspect(request, storage, current.parent)
    assert result["dimension"] == 0 and result["data_version"] == 1343
    assert result["minimum"] == [-17, 80, 4] and result["maximum"] == [-16, 83, 6]
    assert result["chunks"] == 2 and result["blocks"] == 24
    assert result["archive_sha256"] == archive_hash
    assert result["current_level_sha256"] == before["world/level.dat"]["sha256"]
    assert len(result["current_chunks_sha256"]) == 64
    assert inspect(request, storage, current.parent) == result
    assert inventory(current, world_name="world", path_policy="linux-server") == before
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == archive_hash


@pytest.mark.parametrize(
    ("level_changes", "expected"),
    [
        ({"seed": 124}, "world"),
        ({"version": 1344}, "format"),
        ({"mod_version": "2.23.5"}, "format"),
        ({"border": 30.0}, "border"),
    ],
)
def test_refuses_different_world_format_or_border(
    region_inputs, level_changes, expected
):
    request, storage, current, _ = region_inputs
    write_level(current, **level_changes)
    with pytest.raises(InspectionRefused) as error:
        inspect(request, storage, current.parent)
    assert error.value.reason == expected


def test_refuses_missing_overworld_chunk_even_when_nether_has_it(region_inputs):
    request, storage, current, _ = region_inputs
    request.update(minimum=[-33, 80, 4], maximum=[-33, 83, 6])
    with pytest.raises(InspectionRefused) as error:
        inspect(request, storage, current.parent)
    assert error.value.reason == "coverage"


def test_rejects_archive_changed_after_it_was_verified(region_inputs):
    request, storage, current, snapshot = region_inputs
    data = bytearray(snapshot.read_bytes())
    data[-1] ^= 1
    snapshot.write_bytes(data)
    with pytest.raises(InspectionRefused) as error:
        inspect(request, storage, current.parent)
    assert error.value.reason == "snapshot"


@pytest.mark.parametrize("maximum", [[-18, 83, 6], [-16, 256, 6], [1040, 83, 6]])
def test_refuses_reversed_excessive_or_oversized_selection(region_inputs, maximum):
    request, storage, current, _ = region_inputs
    request["maximum"] = maximum
    with pytest.raises(InspectionRefused) as error:
        inspect(request, storage, current.parent)
    assert error.value.reason == "selection"
