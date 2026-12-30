"""Exercise the timer, chat and profile-bound Windows export without a live game."""

import io
import json
import os
from datetime import timedelta
from zipfile import ZipFile

import pytest

from omk.labs.recovery.recovery_console import BACKUP_CHAT
from omk.owner import (
    hourly_backups as hb,
    native_hybrid as nh,
)
from omk.owner.panels import owner_console
from tests.fixtures.unit.owner.native_hybrid import native_job_fixture  # noqa: F401


def _read(job, cmd):
    output = io.BytesIO()
    hb.export_profiles(job.cfg, "dj2", f"profile {job.server} {cmd}", output)
    return output.getvalue()


def test_half_hour_save_and_native_daily_export(native_job):
    job = native_job
    calls = [BACKUP_CHAT["started"], "save-all flush", BACKUP_CHAT["complete"]]
    assert job.run() and job.run()
    assert job.commands == calls
    assert job.published == [b"old"]
    job.now += timedelta(minutes=30)
    (job.world / "level.dat").write_bytes(b"new")
    assert job.run()
    assert job.commands == calls * 2 and job.published == [b"old", b"new"]
    rows = json.loads(_read(job, "list"))
    assert len(rows) == (3 if job.server == "horizon" else 1)
    assert len(hb._exports(job.folder)) == (2 if job.server == "horizon" else 0)
    destination = rf"F:\omkalitycraft_backup\dj2\half-hourly\{job.server}"
    pending = owner_console._view(job.cfg, "backup-status", job.server)
    assert destination in pending.splitlines()
    minutes = ":10 и :40" if job.server == "cte2" else ":20 и :50"
    assert f"Restic каждые 30 минут · {minutes}" in pending
    assert ":04 и :34" in pending
    for entry in rows:
        raw = _read(job, "get " + entry["snapshot"])
        with ZipFile(io.BytesIO(raw)) as z:
            assert z.namelist() == ["world/level.dat"]
        assert len(raw) == entry["bytes"]
    newest = rows[-1]
    _read(job, f"complete {newest['snapshot']} {newest['sha256']}")
    assert (
        hb._read(job.cfg, job.folder / "received.json")["snapshot"]
        == newest["snapshot"]
    )
    overview = owner_console._view(job.cfg, "backup-status", job.server)
    assert "2 из 145" in overview and "30 минут" in overview
    assert rf"{destination}\{newest['snapshot']}\archive.zip" in overview.splitlines()
    if job.server == "horizon":
        assert "06:20" in overview
        job.source.unlink()
        job.source.parent.rmdir()
        assert len(json.loads(_read(job, "list"))) == 2


@pytest.mark.parametrize("reason", ["timeout", "restart"])
def test_failed_capture_never_reissues_save_and_zip_still_available(native_job, reason):
    job = native_job
    job.error = reason == "timeout"
    job.restart = reason == "restart"
    assert not job.run() and not job.run()
    assert job.commands == [
        BACKUP_CHAT["started"],
        "save-all flush",
        BACKUP_CHAT["failed"],
    ]
    assert not job.published
    assert len(json.loads(_read(job, "list"))) == 1


def test_forced_command_only_accepts_named_profiles(native_job):
    job = native_job
    assert job.run()
    for prefix in ("dj2", "pumpkin", "CTE2", "../horizon", "cte2 profile horizon", ""):
        with pytest.raises((ValueError, RuntimeError)):
            hb.export_profiles(
                job.cfg, "dj2", "profile " + prefix + " list", io.BytesIO()
            )
    with pytest.raises(ValueError):
        hb.export(job.cfg, "dj2", "profile " + job.server + " list", io.BytesIO())
    with pytest.raises(ValueError):
        hb.export_profiles(job.cfg, job.server, "list", io.BytesIO())
    with pytest.raises(ValueError):
        _read(job, "get ../../invalid")


def test_wakeup_credits_only_the_elapsed_slot(native_job):
    job = native_job
    offset = 10 if job.server == "cte2" else 20
    job.now = job.now.replace(hour=3, minute=offset - 1)
    assert job.run()
    first = hb._read(job.cfg, job.folder / "hybrid.json")
    assert first["slot"].endswith(f"02:{30 + offset}:00+00:00")
    job.now += timedelta(minutes=1)
    assert job.run()
    last = hb._read(job.cfg, job.folder / "hybrid.json")
    assert last["slot"] == job.now.isoformat()
    if job.server == "horizon":
        assert last["daily"] == last["slot"] and first["daily"] != last["daily"]
    else:
        assert first["daily"] is last["daily"] is None


@pytest.mark.parametrize("native_job", ["cte2"], indirect=True)
@pytest.mark.parametrize(
    ("case", "success"),
    [
        ("empty", True),
        ("monitor", True),
        ("appended", True),
        ("preexisting", False),
        ("rotated", False),
        ("incomplete", False),
        ("chat", False),
        ("order", False),
        ("duplicate", False),
        ("no_level_write", False),
        ("explicit_failure", False),
        ("timeout", False),
        ("restart", False),
        ("oversized", False),
        ("other", False),
    ],
)
def test_cte2_overlapping_rcon_needs_new_save_evidence(
    native_job, monkeypatch, case, success
):
    job = native_job
    log = job.root / "logs/latest.log"
    log.parent.mkdir()
    prefix = (
        b"[03Jan2026 01:02:03.456] [Server thread/INFO] "
        b"[net.minecraft.server.MinecraftServer/]: "
    )
    flush = prefix + b"ThreadedAnvilChunkStorage: All dimensions are saved\n"
    ack = prefix + b"[Rcon: Saved the game]\n"
    log.write_bytes(flush + ack)
    level = job.world / "level.dat"
    os.utime(level, (10, 10))
    send = nh.command
    job.error = case == "timeout"
    job.restart = case == "restart"
    monitor = "There are 0 of a max of 10 players online:"
    monkeypatch.setattr(nh.time, "sleep", lambda _: None)

    def collision(endpoint, secret, text, **kwargs):
        if text != "save-all flush":
            return send(endpoint, secret, text, **kwargs)
        if case != "no_level_write":
            level.write_bytes(b"fresh")
        if case == "rotated":
            log.rename(log.with_suffix(".old"))
            log.write_bytes(flush + ack)
        with log.open("ab") as stream:
            stream.write(
                {
                    "preexisting": b"",
                    "incomplete": flush,
                    "chat": flush + b"[chat] " + ack,
                    "order": ack + flush,
                    "duplicate": flush + ack + ack,
                    "oversized": bytes(262144) + b"\n" + flush + ack,
                }.get(case, flush + ack)
            )
        send(endpoint, secret, text, **kwargs)
        return {
            "empty": "",
            "appended": "Saved the game\n" + monitor,
            "explicit_failure": "The game could not be saved\n" + monitor,
            "other": "Unexpected console output",
        }.get(case, monitor)

    monkeypatch.setattr(nh, "command", collision)
    assert job.run() is success
    assert job.published == ([b"fresh"] if success else [])
    if not success:
        assert not job.run()
    assert job.commands == [
        BACKUP_CHAT["started"],
        "save-all flush",
        BACKUP_CHAT["complete" if success else "failed"],
    ]
