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
