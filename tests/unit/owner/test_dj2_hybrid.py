"""Exercise both destinations on the same captured tree through the owner entry point."""

import io
import json
import sys
import zipfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from omk.owner import hourly_backups as hourly
from omk.owner.hourly_backup_schedule import hybrid_boundaries
from tests.fixtures.unit.owner.dj2_hybrid import (  # noqa: F401
    CONFIRMED,
    hybrid_job_fixture,
)


def test_cutoffs_cover_moscow_midnight_and_a_delayed_morning():
    slot, daily = hybrid_boundaries(datetime.fromisoformat("2026-03-04T00:31:25+03:00"))
    assert slot == datetime(2026, 3, 3, 21, 30, tzinfo=UTC)
    assert daily == datetime(2026, 3, 3, 1, tzinfo=UTC)
    slot, daily = hybrid_boundaries(datetime.fromisoformat("2026-03-04T12:06:42+03:00"))
    assert slot == datetime(2026, 3, 4, 9, tzinfo=UTC)
    assert daily == datetime(2026, 3, 4, 1, tzinfo=UTC)


def test_one_confirmed_save_per_slot_and_one_daily_zip(hybrid_job):
    job = hybrid_job
    for i in range(48):
        job.level.write_bytes(f"version {i}".encode())
        assert job.run() is True
        assert job.run() is None
        assert job.read("restic-latest.json")["slot"] == job.now.isoformat()
        job.now += job.step
    assert [call for call in job.calls if call != "list uuids"] == [
        "say Начинается резервное копирование мира.",
        "save-all flush",
        "say Резервная копия мира сохранена.",
    ] * 48
    assert job.calls.count("list uuids") == 47
    assert job.captures == [f"version {i}".encode() for i in range(48)]
    assert len(hourly._exports(job.folder)) == 1
    assert job.read("restic-latest.json")["count"] == 13
    assert job.run() is True
    assert len(hourly._exports(job.folder)) == 2


def test_cutover_keeps_verified_zip_and_manual_zip_does_not_consume_slot(hybrid_job):
    job = hybrid_job
    legacy = hourly.run(job.settings, "dj2", manual=True)
    job.now += job.step
    assert job.run()
    assert job.read("latest.json")["snapshot"] == legacy["id"]
    job.now += timedelta(days=1)
    manual = hourly.run(job.settings, "dj2", manual=True)
    assert job.run()
    assert job.read("latest.json")["snapshot"] != manual["id"]
    assert job.read("latest.json")["reason"] == "daily"
    assert len(hourly._exports(job.folder)) == 3
    assert len(job.captures) == 2


def test_single_capture_for_both_writers_despite_transient_change(
    hybrid_job, monkeypatch
):
    job = hybrid_job
    read = hourly._capture_snapshot
    delays = []
    attempts = []

    def capture(world, folder, reader):
        attempts.append(1)
        if len(attempts) == 1:
            raise hourly.WorldChanged()
        files = read(world, folder, reader)
        job.level.write_bytes(b"changed")
        return files

    monkeypatch.setattr(hourly, "_capture_snapshot", capture)
    monkeypatch.setattr(hourly.time, "sleep", delays.append)
    assert job.run()
    assert job.calls.count("save-all flush") == 1 and delays == [5]
    assert len(attempts) == 2 and job.captures == [b"fixture"]
    result = io.BytesIO()
    hourly.export(
        job.settings, "dj2", "get " + job.read("latest.json")["snapshot"], result
    )
    with zipfile.ZipFile(result) as z:
        assert z.read("dj2-world/level.dat") == job.captures[0]
    assert not (job.folder / "snapshot-input").exists()
    assert not (job.folder / "incoming.zip").exists()


@pytest.mark.parametrize(
    ("break_zip", "break_restic", "failure"),
    [(True, False, "daily"), (False, True, "restic"), (True, True, "both")],
)
def test_one_backend_can_fail_independently(
    hybrid_job, monkeypatch, break_zip, break_restic, failure
):
    job = hybrid_job
    original = job.publish.side_effect
    with monkeypatch.context() as patch:
        if break_zip:
            patch.setattr(hourly, "_compress", Mock(side_effect=OSError()))
        if break_restic:
            job.publish.side_effect = RuntimeError("sensitive details")
        assert job.run() is False
        assert job.read("run.json")["step"] == failure
        assert job.calls[-1] == "say Резервное копирование мира не удалось."
        assert len(hourly._exports(job.folder)) == int(not break_zip)
        assert bool(job.read("restic-latest.json")) is not break_restic
        assert job.run() is False
        assert job.calls.count("save-all flush") == 1
    job.publish.side_effect = original
    job.now += job.step
    assert job.run()
    assert len(hourly._exports(job.folder)) == 1
    assert job.read("restic-latest.json")["slot"] == job.now.isoformat()


def test_save_timeout_fences_slot_and_next_interval_catches_up(hybrid_job):
    job = hybrid_job
    job.running = False
    assert job.run() is None
    assert not job.calls
    job.running = True
    job.reply = TimeoutError()
    assert job.run() is False
    job.reply = CONFIRMED
    assert job.run() is False
    assert job.calls.count("save-all flush") == 1 and not job.captures
    assert hourly._exports(job.folder) == []
    job.now += 3 * job.step
    assert job.run()
    assert len(hourly._exports(job.folder)) == 1 and len(job.captures) == 1


def test_unconfirmed_main_thread_save_never_archives(hybrid_job):
    job = hybrid_job
    job.reply = "Flushing completedSaved the world"
    assert job.run() is False
    assert job.calls.count("save-all flush") == 1
    assert job.read("run.json")["step"] == "saving"
    assert not job.captures and hourly._exports(job.folder) == []


def test_restart_during_capture_stops_both_writers(hybrid_job, monkeypatch):
    job = hybrid_job
    monkeypatch.setattr(
        hourly.maintenance,
        "snapshot",
        Mock(side_effect=[{"running": True}, {"running": False}]),
    )
    assert job.run() is False
    assert not job.captures and not hourly._exports(job.folder)


def test_overview_separates_zip_and_mirror_acknowledgements(hybrid_job):
    job = hybrid_job
    assert job.run()
    status = hourly.overview(job.settings, "dj2")
    assert "Restic каждые 30 минут" in status
    assert "Передача Restic на Windows ещё не подтверждена" in status
    assert "Ожидаем первый ZIP на Windows" in status
    hourly._write(
        job.settings,
        job.folder / "restic" / "mirror-received.json",
        "complete",
        snapshot="a" * 64,
    )
    status = hourly.overview(job.settings, "dj2")
    assert "Последняя передача Restic на Windows" in status and "aaaaaaaaaaaa" in status
    assert "Ожидаем первый ZIP на Windows" in status
    listed = io.BytesIO()
    hourly.export(job.settings, "dj2", "list", listed)
    assert [r["snapshot"] for r in json.loads(listed.getvalue())] == [
        job.read("latest.json")["snapshot"]
    ]


def test_legacy_restic_receipt_uses_initial_limit(hybrid_job):
    job = hybrid_job
    assert job.run()
    receipt = job.read("restic-latest.json")
    assert receipt.pop("keep") == 13 and receipt.pop("capacity") is None
    hourly._write(job.settings, job.folder / "restic-latest.json", **receipt)
    report = hourly.overview(job.settings, "dj2")
    assert "Снимков на VPS — 1 из 13" in report
    assert "ориентир" not in report and "Свободно при записи" not in report


@pytest.mark.parametrize(
    ("used", "over"),
    [(7 * hourly.GIB, False), (8 * hourly.GIB, False), (8 * hourly.GIB + 1, True)],
)
def test_adaptive_restic_capacity_and_exact_overrun(hybrid_job, used, over):
    job = hybrid_job
    capacity = {
        "repository_bytes": used,
        "budget_bytes": 8 * hourly.GIB,
        "free_bytes": 48 * hourly.GIB,
    }
    job.publish.side_effect = None
    job.publish.return_value = {
        "id": "c" * 64,
        "bytes": 7,
        "count": 51,
        "keep": 337,
        "capacity": capacity,
        "mirror_ready": True,
    }
    assert job.run()
    receipt = job.read("restic-latest.json")
    assert receipt["keep"] == 337 and receipt["capacity"] == capacity
    report = hourly.overview(job.settings, "dj2")
    assert "Снимков на VPS — 51 из 337 · последний cccccccccccc" in report
    assert f"Restic занимает {used / hourly.GIB:.2f} ГиБ · ориентир 8.00 ГиБ" in report
    assert "Свободно при записи — 48.0 ГиБ" in report
    assert ("Расход выше ориентира" in report) is over


def test_opt_in_cli_and_separate_export(hybrid_job, monkeypatch):
    job = hybrid_job
    monkeypatch.setattr(
        sys,
        "argv",
        ["hourly_backups", "--config", str(job.path), "--server", "dj2", "hybrid"],
    )
    assert hourly.main() == 0 and len(job.captures) == 1
    export = Mock()
    monkeypatch.setitem(
        sys.modules, "omk.backups.dj2_mirror", SimpleNamespace(export=export)
    )
    output = io.BytesIO()
    hourly.export(job.settings, "dj2", "restic-head", output)
    export.assert_called_once_with(job.folder / "restic", "restic-head", output)
    with pytest.raises(ValueError):
        hourly.export(job.settings, "cte2", "restic-head", output)
    with pytest.raises(hourly.AdminError):
        hourly.run(job.settings, "cte2", hybrid=True)
    with pytest.raises(hourly.AdminError):
        hourly.run(job.settings, "dj2", hybrid=True, manual=True)


def test_bad_old_zip_does_not_block_initial_restic(hybrid_job):
    job = hybrid_job
    legacy = hourly.run(job.settings, "dj2", manual=True)
    job.now += job.step
    archive = job.folder / "store" / legacy["id"] / "archive.zip"
    data = bytearray(archive.read_bytes())
    data[8] ^= 1
    archive.write_bytes(data)
    assert job.run() is False
    assert job.read("run.json")["step"] == "daily"
    assert job.read("restic-latest.json")["stage"] == "complete"
    assert archive.read_bytes() == data


def test_disk_reserve_protects_prior_generations(hybrid_job, monkeypatch):
    job = hybrid_job
    assert job.run()
    restic = job.read("restic-latest.json")
    archives = hourly._exports(job.folder)
    job.now += timedelta(days=1)
    monkeypatch.setattr(hourly.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    assert job.run() is False
    assert len(job.captures) == 1
    assert restic == job.read("restic-latest.json")
    assert archives == hourly._exports(job.folder)
    assert job.read("run.json")["step"] == "copying"


def test_delayed_clock_does_not_replace_newer_generation(hybrid_job):
    job = hybrid_job
    assert job.run()
    restic = job.read("restic-latest.json")
    job.now -= job.step
    assert job.run() is False
    assert job.read("restic-latest.json") == restic
    assert job.calls.count("save-all flush") == 1


def test_mirror_preparation_error_does_not_discard_local_copy(hybrid_job):
    job = hybrid_job
    job.publish.side_effect = None
    job.publish.return_value = {
        "id": "f" * 64,
        "bytes": 7,
        "count": 1,
        "mirror_ready": False,
    }
    assert job.run()
    assert job.read("restic-latest.json")["snapshot"] == "f" * 64
    report = hourly.overview(job.settings, "dj2")
    assert "Не удалось подготовить зеркало Restic для Windows" in report
    assert "Передача Restic на Windows ещё не подтверждена" in report


EMPTY = "There are 0/20 players online:"


def test_idle_uses_last_restic_slot_not_last_probe_and_keeps_daily_zip(hybrid_job):
    job = hybrid_job
    online = job.roster
    job.roster = EMPTY
    assert job.run()  # Bootstrap both histories without an earlier receipt.
    job.calls.clear()
    job.logs.return_value = "[Server thread/INFO] Saving chunks"
    for index in range(1, 97):
        job.now += job.step
        original = job.read("restic-latest.json"), job.read("latest.json")
        if index % 12:
            assert job.run() is None
            assert job.run() is None
            assert job.read("run.json")["stage"] == "idle"
            assert original == (job.read("restic-latest.json"), job.read("latest.json"))
        else:
            assert job.run()
            assert job.run() is None
            assert job.read("restic-latest.json")["slot"] == job.now.isoformat()
        assert len(job.captures) == 1 + index // 12
        assert len(hourly._exports(job.folder)) == 1 + index // 48
    assert job.calls.count("list uuids") == job.logs.call_count == 88
    assert job.calls.count("save-all flush") == 8
    assert len([c for c in job.calls if c.startswith("say ")]) == 16
    job.now += job.step
    assert job.run() is None
    status = hourly.overview(job.settings, "dj2")
    assert "с прошлой проверки никто не играл" in status and "6 часов" in status
    job.roster = online
    job.now += job.step
    assert job.run()
    assert len(job.captures) == 10 and len(hourly._exports(job.folder)) == 3


@pytest.mark.parametrize(
    "entry",
    [
        "§eFixture§r joined the game",
        "§eFixture§r left the game",
        "Fixture logged in with entity id 21",
        "Fixture joined the game\nFixture left the game",
    ],
)
def test_short_session_after_gap_and_final_logout_are_saved(hybrid_job, entry):
    job = hybrid_job
    job.roster = EMPTY
    assert job.run()
    previous = job.now
    job.now += 3 * job.step
    job.logs.return_value = (
        "2026-11-23T01:15:12.040Z [01:15:12] [Server thread/INFO] "
        "[net.minecraft.server.dedicated.DedicatedServer]: " + entry
    )
    job.level.write_bytes(b"last logout")
    assert job.run()
    args = job.logs.call_args.args
    assert args[0] == "logs" and args[-1] == "synthetic"
    assert args[args.index("--since") + 1] == previous.isoformat()
    assert job.captures[-1] == b"last logout"
    job.logs.return_value = ""
    job.now += job.step
    assert job.run() is None
    job.now = previous + timedelta(days=1, minutes=30)
    assert job.run()
    assert len(hourly._exports(job.folder)) == 2


@pytest.mark.parametrize(
    "failure", ["roster", "timeout", "docker", "truncated", "restart"]
)
def test_missing_activity_data_cannot_suppress_a_backup(hybrid_job, failure):
    job = hybrid_job
    job.roster = EMPTY
    assert job.run()
    job.now += job.step
    if failure == "roster":
        job.roster = "unknown"
    elif failure == "timeout":
        job.roster = TimeoutError()
    elif failure == "docker":
        job.logs.side_effect = hourly.AdminError("no log")
    elif failure == "truncated":
        job.logs.return_value = "irrelevant log\n" * 10000
    else:
        job.started = (job.now - timedelta(minutes=5)).isoformat()
    assert job.run() and len(job.captures) == 2
    assert job.run() is None
    assert job.calls.count("save-all flush") == 2
    assert job.calls.count("list uuids") <= 1


def test_zip_is_due_at_0400_even_with_a_recent_restic_snapshot(hybrid_job):
    job = hybrid_job
    job.now -= job.step
    assert job.run()
    job.roster = EMPTY
    job.now += job.step
    assert job.run()
    assert job.run() is None
    assert job.calls.count("save-all flush") == 2
    assert "list uuids" not in job.calls
    assert len(job.captures) == len(hourly._exports(job.folder)) == 2
    job.now += job.step
    assert job.run() is None


@pytest.mark.parametrize(
    "failure",
    [
        "lost",
        "failed",
        "future",
        "invalid_time",
        "unaligned",
        "missing_id",
        "corrupt",
        "stale",
    ],
)
def test_idle_requires_a_recent_completed_restic_receipt(hybrid_job, failure):
    job = hybrid_job
    job.roster = EMPTY
    assert job.run()
    job.now += job.step
    p = job.folder / "restic-latest.json"
    row = job.read(p.name)
    if failure == "lost":
        p.unlink()
    elif failure == "corrupt":
        p.write_text("invalid json")
    else:
        if failure == "failed":
            row["stage"] = "failed"
        elif failure == "future":
            row["slot"] = (job.now + job.step).isoformat()
        elif failure == "invalid_time":
            row["slot"] = "not a timestamp"
        elif failure == "unaligned":
            row["slot"] = (job.now - job.step - timedelta(seconds=1)).isoformat()
        elif failure == "missing_id":
            del row["snapshot"]
        else:
            row["slot"] = (job.now - timedelta(hours=7)).isoformat()
        hourly._write(job.settings, p, **row)
    assert job.run() and len(job.captures) == 2
    assert "list uuids" not in job.calls
    assert job.read(p.name)["slot"] == job.now.isoformat()
    job.now += job.step
    assert job.run() is None


def test_manual_zip_does_not_consume_activity_or_bypass_idle_fence(hybrid_job):
    job = hybrid_job
    assert job.run()
    job.now += job.step
    assert job.run()
    job.roster = EMPTY
    job.now += job.step
    assert job.run() is None
    checkpoint = job.read("hybrid.json")
    assert checkpoint["stage"] == "idle"
    assert hourly.run(job.settings, "dj2", manual=True)
    assert job.read("hybrid.json") == checkpoint and job.run() is None
    job.now += job.step * 11
    assert job.run() and len(job.captures) == 3
    assert len(hourly._exports(job.folder)) == 2


def test_ambiguous_save_recovers_next_interval_even_after_logout(hybrid_job):
    job = hybrid_job
    assert job.run()
    job.now += job.step
    job.reply = TimeoutError()
    assert job.run() is False
    job.reply = CONFIRMED
    job.roster = EMPTY
    assert job.run() is False
    assert job.calls.count("save-all flush") == 2
    job.now += job.step
    assert job.run() and len(job.captures) == 2
    assert job.calls.count("save-all flush") == 3
    job.now += job.step
    assert job.run() is None
