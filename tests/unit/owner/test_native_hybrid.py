"""Exercise the timer, chat and profile-bound Windows export without a live game."""

import io
import json
from datetime import timedelta
from zipfile import ZipFile

import pytest

from omk.owner import hourly_backups as hb
from omk.owner.panels import owner_console
from tests.fixtures.unit.owner.native_hybrid import native_job_fixture  # noqa: F401


def _read(job, cmd):
    output = io.BytesIO()
    hb.export_profiles(job.cfg, "dj2", f"profile {job.server} {cmd}", output)
    return output.getvalue()


def test_half_hour_save_and_native_daily_export(native_job):
    job = native_job
    calls = [hb.BACKUP_CHAT["started"], "save-all flush", hb.BACKUP_CHAT["complete"]]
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
    assert job.server in overview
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
        hb.BACKUP_CHAT["started"],
        "save-all flush",
        hb.BACKUP_CHAT["failed"],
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
