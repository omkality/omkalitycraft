"""Simulate ZIP writers, player exits and a single owner observation per timer tick."""

import contextlib
import os
import zipfile
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from omk.owner import native_backup_schedule as schedule

STAMP = "2024-01-03_04-05-06"
START = int(datetime(2024, 1, 3, 4, 5, 6, tzinfo=UTC).timestamp())


def _setup(tmp_path, monkeypatch, server):
    root = tmp_path.resolve()
    adapter, folder, _, data = schedule.LAYOUT[server]
    (root / folder).mkdir()
    directory = root / "world" / data
    directory.mkdir(parents=True)
    file = directory / "player.dat"
    file.write_bytes(b"synthetic")
    os.utime(file, (START - 60, START - 60))
    name = f"world_{STAMP}.zip" if server == "cte2" else f"{STAMP}-auto.zip"
    archive = root / folder / name
    endpoint = SimpleNamespace(adapter=adapter)
    config = SimpleNamespace(game_consoles={server: endpoint}, servers={server: root})
    roster = Mock(return_value={})
    monkeypatch.setattr(schedule, "player_roster", roster)
    monkeypatch.setattr(schedule, "game_credential", lambda *_: (endpoint, "test"))
    monkeypatch.setattr(schedule, "operations_clear", lambda *_: None)
    monkeypatch.setattr(
        schedule.admin_backups, "locked", lambda *_: contextlib.nullcontext()
    )
    apply = Mock(return_value=True)
    if server == "horizon":
        monkeypatch.setattr(schedule.horizon_console, "set_backup_interval", apply)
    else:
        monkeypatch.setattr(schedule.cte2_interval, "set_interval", apply)
    return SimpleNamespace(
        path=archive,
        player=file,
        config=config,
        apply=apply,
        roster=roster,
        run=lambda **kwargs: schedule.update(config, server, **kwargs),
    )


def _zip(path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("world/level.dat", b"fixture")


@pytest.mark.parametrize("server", ["cte2", "horizon"])
def test_idle_online_exit_before_poll_and_return_to_idle(tmp_path, monkeypatch, server):
    job = _setup(tmp_path, monkeypatch, server)
    _zip(job.path)
    assert job.run(inspect_only=True) == (360, False)
    job.apply.assert_not_called()
    assert job.run() == (360, True)
    job.roster.return_value = {"id": "user"}
    assert job.run() == (30, True)
    job.roster.return_value = {}
    # A short session ended in the same second as the previous ZIP started.
    os.utime(job.player, (START, START))
    assert job.run() == (30, True)
    if server == "horizon":
        _zip(job.path.parent / "2024-01-03_06-00-00-omk-manual.zip")
        assert job.run() == (30, True)
    _zip(job.path.with_name(job.path.name.replace("04-05-06", "04-35-06")))
    assert job.run() == (360, True)
    assert job.apply.call_args.args[-1] == 360


@pytest.mark.parametrize("server", ["cte2", "horizon"])
def test_absent_broken_or_empty_baseline_cannot_slow_backups(
    tmp_path, monkeypatch, server
):
    job = _setup(tmp_path, monkeypatch, server)
    assert job.run()[0] == 30
    job.path.write_bytes(b"incomplete")
    assert job.run()[0] == 30
    with zipfile.ZipFile(job.path, "w") as archive:
        archive.writestr("unrelated", b"irrelevant")
    assert job.run()[0] == 30
    _zip(job.path)
    assert job.run()[0] == 360
    job.player.parent.rename(job.player.parent.with_name("missing"))
    assert job.run()[0] == 30


def test_wrong_profile_and_unavailable_roster_never_write_config(tmp_path, monkeypatch):
    job = _setup(tmp_path, monkeypatch, "horizon")
    job.roster.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError, match="offline"):
        job.run()
    job.config.game_consoles["horizon"].adapter = "forge120-rcon-v1"
    with pytest.raises(ValueError, match="Unexpected"):
        job.run()
    with pytest.raises(ValueError, match="Expected"):
        schedule.update(job.config, "dj2")
    job.apply.assert_not_called()


def test_do_not_retry_unconfirmed_schedule_change(tmp_path, monkeypatch):
    job = _setup(tmp_path, monkeypatch, "cte2")
    job.apply.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        job.run()
    assert job.apply.call_count == 1
