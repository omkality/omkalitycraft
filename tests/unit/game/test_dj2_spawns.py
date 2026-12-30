import argparse
from pathlib import Path

import pytest

from omk.game.policies import dj2_spawns
from omk.game.policies.dj2_spawns import configure_spawns
from omk.game.policy_cli import add_policy_commands, run_policy
from omk.labs.dj2.dj2_lab import _copy_server
from tests.fixtures.unit.game.dj2_spawns import spawn_config, staged_dj2

__all__ = ["staged_dj2"]


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_preview_then_apply_is_reversible_and_only_changes_two_values(
    staged_dj2, monkeypatch, newline
):
    path = staged_dj2 / "config" / dj2_spawns.TWEAKS
    before = spawn_config(newline=newline)
    path.write_bytes(before)
    parser = argparse.ArgumentParser()
    add_policy_commands(parser.add_subparsers())
    args = ["policy", "dj2-spawns", "--server-directory", str(staged_dj2)]
    preview = run_policy(parser.parse_args(args))
    assert preview == {
        "ok": True,
        "previous_monster_cap": 70,
        "monster_cap": 170,
        "change_required": True,
        "writes": False,
    }
    assert path.read_bytes() == before
    assert run_policy(parser.parse_args([*args, "--apply"])) == {
        **preview,
        "writes": True,
    }
    assert path.read_bytes() == spawn_config(170, newline)
    assert not configure_spawns(staged_dj2, apply=True)["writes"]
    for previous, cap in ((170, 210), (210, 140), (140, 70)):
        monkeypatch.setenv(dj2_spawns.ENV, str(cap))
        result = configure_spawns(staged_dj2, apply=True)
        assert result["previous_monster_cap"] == previous and result["writes"]
        assert path.read_bytes() == spawn_config(cap, newline)
    assert path.read_bytes() == before


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_default_migrates_existing_triple_cap_without_other_edits(staged_dj2, newline):
    path = staged_dj2 / "config" / dj2_spawns.TWEAKS
    before = spawn_config(210, newline)
    path.write_bytes(before)
    assert configure_spawns(staged_dj2) == {
        "previous_monster_cap": 210,
        "monster_cap": 170,
        "change_required": True,
        "writes": False,
    }
    assert path.read_bytes() == before
    assert configure_spawns(staged_dj2, apply=True)["writes"]
    assert path.read_bytes() == before.replace(b'Monster Cap"=210', b'Monster Cap"=170')
    assert not configure_spawns(staged_dj2, apply=True)["writes"]


@pytest.mark.parametrize("cap", ["0", "130", "171", "211", "-1", "70 ", "210\n", ""])
def test_reject_unreviewed_limits(staged_dj2, monkeypatch, cap):
    monkeypatch.setenv(dj2_spawns.ENV, cap)
    with pytest.raises(ValueError, match="OMK_DJ2_MONSTER_CAP"):
        configure_spawns(staged_dj2, apply=True)
    assert (staged_dj2 / "config" / dj2_spawns.TWEAKS).read_bytes() == spawn_config()


@pytest.mark.parametrize(
    ("key", "changed"),
    [
        (b'Creature Cap"=10', b'Creature Cap"=12'),
        (b'Ambient Cap"=15', b'Ambient Cap"=5'),
        (b'Water Creature Cap"=5', b'Water Creature Cap"=15'),
        (b'Monster Cap"=70', b'Monster Cap"=500'),
        (b'Toggle"=false', b'Toggle"=false\nB:"[1] Spawn Caps Toggle"=true'),
        (b"entities {", b"players {"),
        (b'"spawn caps" {', b'"spawn caps" {\n}\n"spawn caps"  {'),
        (b'"spawn caps" {', b'"missing" {'),
        (b"# end", b"}"),
    ],
)
def test_refuse_drift_in_inactive_override_without_writing(staged_dj2, key, changed):
    path = staged_dj2 / "config" / dj2_spawns.TWEAKS
    before = spawn_config().replace(key, changed)
    path.write_bytes(before)
    with pytest.raises(ValueError):
        configure_spawns(staged_dj2, apply=True)
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "fault", ["wrong_jar", "two_jars", "client", "disabled", "hardlink"]
)
def test_reject_unreviewed_or_shared_files(staged_dj2, fault):
    path = staged_dj2 / "config" / dj2_spawns.TWEAKS
    if fault == "wrong_jar":
        (staged_dj2 / "mods" / dj2_spawns.JAR).write_bytes(b"unknown build")
    elif fault == "two_jars":
        (staged_dj2 / "mods/UniversalTweaks-extra.jar").write_bytes(b"extra")
    elif fault == "client":
        (staged_dj2 / "server.properties").unlink()
    elif fault == "disabled":
        (staged_dj2 / "config" / dj2_spawns.GENERAL).write_bytes(
            b' B:"Master Switch: Tweaks"=false\n'
        )
    else:
        (staged_dj2 / "other.cfg").hardlink_to(path)
    with pytest.raises((ValueError, FileNotFoundError)):
        configure_spawns(staged_dj2, apply=True)
    assert path.read_bytes() == spawn_config()


def test_failed_replace_leaves_original_and_no_partial_file(staged_dj2, monkeypatch):
    folder = staged_dj2 / "config"
    before = set(folder.iterdir())

    def unavailable(*_args):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "replace", unavailable)
    with pytest.raises(PermissionError, match="locked"):
        configure_spawns(staged_dj2, apply=True)
    assert (folder / dj2_spawns.TWEAKS).read_bytes() == spawn_config()
    assert set(folder.iterdir()) == before


def test_new_lab_stages_policy_without_touching_source(staged_dj2, tmp_path):
    (staged_dj2 / "config/normalasm.cfg").write_text("B:optimizeFMLRemapper=true\n")
    (staged_dj2 / "config/ftbutilities.cfg").write_text("rtp_min_distance=1000.0\n")
    core = tmp_path / "core.jar"
    core.write_bytes(b"fixture")
    mods = tmp_path / "mods.json"
    mods.write_text('{"fixture":"1"}')
    lab, _ = _copy_server(
        argparse.Namespace(server_source=staged_dj2, core=core, mods_json=mods),
        tmp_path,
    )
    assert (lab / "config" / dj2_spawns.TWEAKS).read_bytes() == spawn_config(170)
    assert (staged_dj2 / "config" / dj2_spawns.TWEAKS).read_bytes() == spawn_config()
