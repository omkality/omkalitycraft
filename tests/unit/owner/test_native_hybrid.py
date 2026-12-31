"""Exercise the timer, chat and profile-bound Windows export without a live game."""

import io
import json
import os
from datetime import timedelta
from zipfile import ZipFile

import pytest

from omk.labs.recovery.recovery_console import BACKUP_CHAT
from omk.owner import (
    cte2_reset,
    horizon_reset,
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


@pytest.mark.parametrize("native_job", ["cte2"], indirect=True)
def test_offline_empty_first_directory_is_distinct_from_corrupt_zip(native_job):
    job = native_job
    job.identity = None
    job.source.unlink()
    assert job.run()
    job.source.parent.rmdir()
    assert job.run()
    job.source.parent.mkdir()
    job.source.write_bytes(b"bad")
    assert not job.run() and not job.commands
    assert hb._read(job.cfg, job.folder / "run.json")["step"] == "daily"


@pytest.mark.parametrize("native_job", ["cte2", "horizon", "pumpkin"], indirect=True)
def test_confirmed_shutdown_skips_only_capture_and_resumes_in_same_slot(native_job):
    job = native_job
    job.identity = None
    assert job.run()
    assert not job.commands and not job.published
    assert not (job.folder / "hybrid.json").exists()
    assert not (job.folder / "restic-latest.json").exists()
    report = owner_console._view(job.cfg, "backup-status", job.server)
    assert "Пропущено" in report and "Restic каждые 30 минут" in report
    if job.server != "pumpkin":
        assert len(json.loads(_read(job, "list"))) == 1
    job.identity = "fresh"
    assert job.run() and len(job.published) == 1
    latest = (job.folder / "restic-latest.json").read_bytes()
    commands = job.commands.copy()
    job.identity = None
    job.now += timedelta(minutes=30)
    assert job.run()
    assert job.commands == commands
    assert (job.folder / "restic-latest.json").read_bytes() == latest


@pytest.mark.parametrize("native_job", ["cte2"], indirect=True)
@pytest.mark.parametrize(
    "exit_code,active,result,ok",
    [
        (0, "inactive", "success", True),
        (143, "inactive", "success", True),
        (137, "inactive", "success", False),
        (0, "active", "success", False),
        (0, "inactive", "exit-code", False),
        (0, "failed", "exit-code", False),
        (0, "deactivating", "success", False),
    ],
)
def test_stopped_container_requires_matching_clean_unit(
    native_job, monkeypatch, exit_code, active, result, ok
):

    job = native_job
    monkeypatch.setattr(nh, "_identity", job.real_identity)
    monkeypatch.setattr(nh.admin_backups, "local_engine", lambda: None)
    monkeypatch.setattr(cte2_reset, "game_credential", lambda *_: (None, None))
    monkeypatch.setattr(
        cte2_reset.Forge120ResetAdapter,
        "_snapshot",
        lambda _: (
            "id",
            "cte2",
            {"Running": False, "Status": "exited", "ExitCode": exit_code},
        ),
    )

    def show(*args):
        assert args[-1] == cte2_reset.GAME_UNIT
        if "ExecStart" in args:
            return "argv[]=/usr/bin/docker start cte2 ; argv[]=/usr/bin/docker stop --timeout 120 cte2 ;"
        return f"LoadState=loaded\nResult={result}\nActiveState={active}\n"

    monkeypatch.setattr(cte2_reset, "systemctl", show)
    assert job.run() is ok
    assert not job.commands and not (job.folder / "hybrid.json").exists()
    assert hb._read(job.cfg, job.folder / "run.json")["stage"] == (
        "offline" if ok else "failed"
    )
    with pytest.raises(nh.AdminError):
        cte2_reset.Forge120ResetAdapter(job.cfg, job.server).invocation()


@pytest.mark.parametrize("native_job", ["horizon", "pumpkin"], indirect=True)
@pytest.mark.parametrize(
    "active,result,ok",
    [
        ("inactive", "success", True),
        ("inactive", "exit-code", False),
        ("failed", "exit-code", False),
        ("activating", "success", False),
    ],
)
def test_service_must_have_clean_result(native_job, monkeypatch, active, result, ok):

    job = native_job
    monkeypatch.setattr(nh, "_identity", job.real_identity)
    (job.root / "server.toml").write_text('[world]\nname="world"\n', encoding="utf-8")

    def show(*args):
        assert args[-1] == f"omk-{job.server}@{job.server}.service"
        return (
            f"WorkingDirectory={job.root}\nLoadState=loaded\nActiveState={active}\nResult={result}\nInvocationID=\n"
            + ("ExecMainStartTimestampMonotonic=0\n" if job.server == "pumpkin" else "")
        )

    monkeypatch.setattr(horizon_reset, "systemctl", show)
    monkeypatch.setattr(nh.pumpkin_backup, "_systemctl", show)
    assert job.run() is ok
    assert not job.commands and not (job.folder / "hybrid.json").exists()
    assert hb._read(job.cfg, job.folder / "run.json")["stage"] == (
        "offline" if ok else "failed"
    )


@pytest.mark.parametrize("native_job", ["pumpkin"], indirect=True)
def test_pumpkin_daily_archive_and_restic_include_plugin_data(native_job):
    job = native_job
    folder = job.root / nh.pumpkin_backup.DATA
    folder.mkdir(parents=True)
    for name in ("claims.json", "homes.json", "project-moderation.json"):
        (folder / name).write_bytes(b"{}")
    assert job.run() and job.run()
    assert [row[0] for row in job.commands] == [
        "minecraft:server/system_message",
        "minecraft:server/save",
        "minecraft:server/system_message",
    ]
    assert job.commands[0][1][0]["message"]["literal"] == BACKUP_CHAT["started"][4:]
    assert job.commands[2][1][0]["message"]["literal"] == BACKUP_CHAT["complete"][4:]
    assert job.inventory == {
        "world/level.dat",
        f"{nh.pumpkin_backup.DATA}/claims.json",
        f"{nh.pumpkin_backup.DATA}/homes.json",
    }
    rows = json.loads(_read(job, "list"))
    assert len(rows) == 1
    with ZipFile(io.BytesIO(_read(job, "get " + rows[0]["snapshot"]))) as z:
        assert set(z.namelist()) == job.inventory
        assert z.read("world/level.dat") == b"old"
    report = owner_console._view(job.cfg, "backup-status", job.server)
    assert (
        ":25 и :55" in report and "06:25" in report and r"half-hourly\pumpkin" in report
    )
    job.now += timedelta(minutes=30)
    assert job.run() and len(job.published) == 2
    assert len(json.loads(_read(job, "list"))) == 1


@pytest.mark.parametrize("native_job", ["pumpkin"], indirect=True)
@pytest.mark.parametrize("reason", ["restart", "error"])
def test_pumpkin_save_requires_fresh_write_and_same_instance(native_job, reason):
    job = native_job
    setattr(job, reason, True)
    assert not job.run() and not job.run()
    assert len(job.commands) == 3
    assert job.commands[-1][1][0]["message"]["literal"] == BACKUP_CHAT["failed"][4:]
    assert not job.published and not hb._exports(job.folder)


@pytest.mark.parametrize("native_job", ["pumpkin"], indirect=True)
def test_only_empty_provisioned_pumpkin_can_report_pending(native_job):
    job = native_job
    folder = job.folder / "restic"
    folder.mkdir(parents=True, mode=0o700)
    path = folder / "ledger.json"
    with pytest.raises(nh.AdminError):
        _read(job, "restic-head")
    data = {"profile": "pumpkin", "sequence": 0, "kept": [], "pending": None}
    hb._write_private(path, job.cfg.private, data)
    assert _read(job, "restic-head") == b"pending\n"
    for extra in (
        {"sequence": 1},
        {"pending": {"tag": "incomplete"}},
        {"profile": "cte2"},
    ):
        hb._write_private(path, job.cfg.private, {**data, **extra})
        with pytest.raises((OSError, ValueError, RuntimeError)):
            _read(job, "restic-head")
