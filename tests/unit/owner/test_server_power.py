import zipfile
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from omk.owner import pumpkin_backup, server_power
from omk.owner.admin import AdminError
from omk.shared.server_state import deliberately_stopped


def test_stop_waits_for_a_verified_backup_and_sets_the_public_state(
    monkeypatch, tmp_path
):
    actions = []
    running = server_power.Snapshot(True, "current")
    runtime = SimpleNamespace(
        snapshot=lambda: running,
        backup=lambda *_: actions.append("archive") or "verified",
        stop=lambda *_: actions.append("stop"),
    )
    monkeypatch.setenv("OMK_PUBLIC_SERVER_STATE_DIR", str(tmp_path.resolve()))
    monkeypatch.setattr(server_power.admin_backups, "locked", lambda _: nullcontext())
    monkeypatch.setattr(server_power, "operations_clear", lambda *_: None)
    monkeypatch.setattr(server_power, "ManagedPower", lambda *_: runtime)
    server_power.change(object(), "horizon", "server-stop", progress=actions.append)
    assert actions == ["backup", "archive", "stopping", "stop"]
    assert deliberately_stopped(tmp_path.resolve(), "horizon")


def test_failed_backup_never_calls_stop(monkeypatch):
    def broken(*_):
        raise zipfile.BadZipFile("Incomplete snapshot")

    def stop(*_):
        pytest.fail("A failed backup must prevent sending a shutdown command")

    runtime = SimpleNamespace(
        snapshot=lambda: server_power.Snapshot(True, "current"),
        backup=broken,
        stop=stop,
    )
    monkeypatch.delenv("OMK_PUBLIC_SERVER_STATE_DIR", raising=False)
    monkeypatch.setattr(server_power.admin_backups, "locked", lambda _: nullcontext())
    monkeypatch.setattr(server_power, "operations_clear", lambda *_: None)
    monkeypatch.setattr(server_power, "ManagedPower", lambda *_: runtime)
    with pytest.raises(server_power.BackupFailed):
        server_power.change(object(), "horizon", "server-stop")


@pytest.mark.parametrize(
    ("server", "override", "ready_at", "elapsed", "interval"),
    [
        ("dj2", None, 306, 306, 2),
        ("dj2", None, None, 600, 2),
        ("dj2", "30", None, 30, 2),
        ("pumpkin", "30", None, 240, 0.5),
    ],
)
def test_start_polls_readiness_without_sending_start_again(
    monkeypatch, server, override, ready_at, elapsed, interval
):
    actions, polls = [], []
    now = 0

    def sleep(seconds):
        nonlocal now
        now += seconds

    def roster(*_):
        polls.append(now)
        if ready_at is None or now < ready_at:
            raise ConnectionRefusedError

    key = "OMK_MAINTENANCE_START_TIMEOUT_SECONDS"
    if override is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, override)
    unit = "omk-pumpkin@pumpkin.service" if server == "pumpkin" else None
    runtime = SimpleNamespace(
        server=server,
        unit=unit,
        gates=(),
        config=object(),
        snapshot=lambda: server_power.Snapshot(True, "container/new"),
    )
    monkeypatch.setattr(
        server_power, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep)
    )
    monkeypatch.setattr(
        server_power.admin_backups, "docker", lambda *args: actions.append(args)
    )
    monkeypatch.setattr(
        server_power, "systemctl", lambda *args, **kw: actions.append(args)
    )
    monkeypatch.setattr(
        server_power.admin_maintenance, "game_credential", lambda *_: (None, None)
    )
    monkeypatch.setattr(server_power, "player_roster", roster)
    expected = pytest.raises(AdminError) if ready_at is None else nullcontext()
    with expected:
        server_power.ManagedPower.start(
            runtime, server_power.Snapshot(False, "container/old")
        )
    assert actions == [("start", unit or "container")]
    assert now == elapsed
    assert len(polls) == elapsed // interval + (ready_at is not None)
    assert polls == [i * interval for i in range(len(polls))]


def test_invalid_dj2_start_timeout_fails_before_docker(monkeypatch):
    key = "OMK_MAINTENANCE_START_TIMEOUT_SECONDS"
    monkeypatch.setenv(key, "0")
    monkeypatch.setattr(
        server_power.admin_backups,
        "docker",
        lambda *_: pytest.fail("Start requires valid settings"),
    )
    with pytest.raises(AdminError, match=key):
        server_power.ManagedPower.start(
            SimpleNamespace(server="dj2", unit=None),
            server_power.Snapshot(False, "container/old"),
        )


def test_pumpkin_save_acknowledgement_without_a_new_save_refuses_the_backup(
    monkeypatch, tmp_path
):
    world = tmp_path / "world"
    world.mkdir()
    (world / "level.dat").write_bytes(b"old save")
    monkeypatch.setattr(pumpkin_backup, "active_invocation", lambda *_: "current")
    monkeypatch.setattr(pumpkin_backup, "invocation_log", lambda *_: "")
    monkeypatch.setattr(pumpkin_backup, "game_credential", lambda *_: (None, None))
    monkeypatch.setattr(pumpkin_backup, "menu_action", lambda *_: "Save acknowledged")
    config = SimpleNamespace(servers={"pumpkin": tmp_path})
    with pytest.raises(AdminError, match="не подтвердил сохранение"):
        pumpkin_backup.create_live(config, "pumpkin", "service", "current", print)
