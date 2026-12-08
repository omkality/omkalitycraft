"""Check shared player-recovery rules and the cold reset rollback boundary."""

import gzip
import os

import pytest

from omk.owner.admin import AdminError
from omk.owner.cold_world_reset import WorldResetTarget, install
from omk.owner.reset_playerdata import OVERWORLD, player_edits
from omk.shared.nbt import Tag, read_nbt, write_nbt

TARGET = "pack:remote/dungeon"
OLD_PLAYER = "b9e89caf-0c19-48f0-aaed-d0cf72263df4.dat_old"
PLAYER = OLD_PLAYER.removesuffix("_old")


def _save(path, data):
    path.write_bytes(gzip.compress(write_nbt("", data)))


def test_selective_reset_evacuates_saved_player_and_regenerates_only_the_target(
    tmp_path,
):
    folder = tmp_path / "players/data"
    folder.mkdir(parents=True)
    data = {
        "Dimension": Tag(8, TARGET),
        "Pos": Tag(9, (6, [Tag(6, 50.0)] * 3)),
        "Motion": Tag(9, (6, [Tag(6, -2.0)] * 3)),
        "fall_distance": Tag(6, 15.0),
        "RootVehicle": Tag(10, {}),
        "respawn": Tag(10, {"dimension": Tag(8, TARGET)}),
        "SpawnDimension": Tag(8, TARGET),
        "SpawnX": Tag(3, 5),
        "Inventory": Tag(9, (10, [Tag(10, {"id": Tag(8, "minecraft:diamond")})])),
        "XpLevel": Tag(3, 12),
    }
    _save(folder / PLAYER, data)
    _save(folder / OLD_PLAYER, {**data, "Dimension": Tag(8, "minecraft:the_end")})
    calls = []

    def landing():
        calls.append(True)
        return -10, 72, 12

    edits = dict(player_edits(tmp_path, "players/data", TARGET, landing))
    assert calls == [True]
    now = read_nbt(gzip.decompress(edits[folder / PLAYER]))[1]
    old = read_nbt(gzip.decompress(edits[folder / OLD_PLAYER]))[1]
    assert now["Dimension"] == Tag(8, OVERWORLD)
    assert [row.value for row in now["Pos"].value[1]] == [-9.5, 72.0, 12.5]
    assert [row.value for row in now["Motion"].value[1]] == [0.0, 0.0, 0.0]
    assert now["fall_distance"] == Tag(6, 0.0)
    assert now["Inventory"] == old["Inventory"] == data["Inventory"]
    assert now["XpLevel"] == old["XpLevel"] == data["XpLevel"]
    assert "RootVehicle" not in now
    assert old["Dimension"] == Tag(8, "minecraft:the_end")
    assert old["Pos"] == data["Pos"]
    for row in (now, old):
        assert not row.keys() & {"respawn", "SpawnDimension", "SpawnX"}


def test_preparing_without_affected_players_does_not_require_a_landing(tmp_path):
    players = tmp_path / "playerdata"
    players.mkdir()
    _save(players / PLAYER, {"Dimension": Tag(8, OVERWORLD)})

    def unsupported():
        raise AssertionError("Only a player in this dimension needs a landing")

    assert list(player_edits(tmp_path, "playerdata", TARGET, unsupported)) == []


@pytest.mark.skipif(os.name == "nt", reason="cold world installation runs on Linux")
def test_installation_failure_restores_world_and_player_file(tmp_path, monkeypatch):
    world = tmp_path / "dimension"
    world.mkdir()
    before = world / "marker"
    before.write_bytes(b"world")
    player = tmp_path / PLAYER
    player.write_bytes(b"original")
    pending = tmp_path / ".pending"
    rename = type(player).rename

    def fail(source, target):
        if source.name == f"new-{PLAYER}" and target == player:
            raise OSError("fixture disk failure")
        return rename(source, target)

    monkeypatch.setattr(type(player), "rename", fail)
    with pytest.raises(OSError, match="fixture disk failure"):
        install(
            tmp_path,
            pending,
            WorldResetTarget(TARGET, TARGET, world),
            "snapshot-example",
            [(player, b"evacuated")],
            lambda: None,
        )
    assert before.read_bytes() == b"world"
    assert player.read_bytes() == b"original"
    assert not pending.exists()


def test_unverified_landing_never_changes_a_player_file(tmp_path):
    players = tmp_path / "playerdata"
    players.mkdir()
    path = players / PLAYER
    _save(path, {"Dimension": Tag(8, TARGET)})
    before = path.read_bytes()

    def unsupported():
        raise AdminError("unsafe landing")

    with pytest.raises(AdminError, match="unsafe landing"):
        list(player_edits(tmp_path, "playerdata", TARGET, unsupported))
    assert path.read_bytes() == before


@pytest.mark.skipif(os.name == "nt", reason="cold world installation runs on Linux")
def test_full_install_preserves_configuration_and_stages_the_old_world(tmp_path):
    world = tmp_path / "world"
    settings = world / "serverconfig"
    settings.mkdir(parents=True)
    (settings / "rules.toml").write_text("mode = 1")
    (world / "level.dat").write_bytes(b"old world")
    pending = tmp_path / ".pending"
    install(
        tmp_path,
        pending,
        WorldResetTarget(OVERWORLD, "Верхний мир", world),
        "snapshot-example",
        [],
        lambda: None,
        retained=("serverconfig", "datapacks"),
    )
    assert (world / "serverconfig/rules.toml").read_text() == "mode = 1"
    assert not (world / "level.dat").exists()
    assert (pending / "world/level.dat").read_bytes() == b"old world"
    assert not (pending / "moving").exists()
