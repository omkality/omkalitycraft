"""The explicit restart must never shorten notice or retry a mutation."""

from dataclasses import replace
from datetime import timedelta

import pytest

from omk.labs.recovery.recovery_console import ConsoleError
from omk.owner.admin import AdminError
from omk.owner.maintenance import planned_restart as restart
from tests.fixtures.unit.owner.dj2_hybrid import hybrid_job_fixture  # noqa: F401
from tests.fixtures.unit.owner.planned_restart import (  # noqa: F401
    STEPS,
    planned_fixture,
)


def test_preflight_observes_core_without_announcing(planned):
    assert restart.ready(planned.config, planned.old) == planned.boot
    assert planned.commands == [
        "list omk-maintenance probe",
        "list omk-maintenance operators",
    ]
    assert not planned.steps


@pytest.mark.parametrize("online", [0, 3])
def test_restart_requires_all_five_notices_then_a_new_ready_boot(planned, online):
    planned.delivered = online
    assert planned.run() == planned.new
    assert planned.notices == [(300, 0), (180, 120), (60, 240), (30, 270), (10, 290)]
    assert planned.steps == [(name, 300) for name in STEPS]
    op = planned.report["id"].removeprefix("snapshot-")
    assert [s for s in planned.commands if "warn" in s] == [
        f"list omk-maintenance warn {'b' * 32} {op} {n}" for n in (300, 180, 60, 30, 10)
    ]
    assert planned.progress[:5] == [
        f"notice-{n}-delivered-{online}" for n in (300, 180, 60, 30, 10)
    ]
    assert "fixture-value" not in repr(planned.progress)


def test_late_receipt_never_shortens_remaining_time(planned):
    def late(_):
        planned.now += 2

    planned.after_notice = late
    planned.run()
    assert planned.notices[-1] == (10, 298)
    assert planned.steps[0] == ("close", 310)


def test_missed_phase_aborts_without_skipping_or_repeating_a_warning(planned):
    planned.lag = 6
    with pytest.raises(AdminError):
        planned.run()
    assert planned.notices == [(300, 0)] and not planned.steps


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "unverified",
        "other",
        "hash",
        "sequence",
        "tampered",
        "stale",
        "missing-file",
        "previous-boot",
    ],
)
def test_any_unconfirmed_backup_prevents_even_the_first_warning(planned, case):
    if case == "missing":
        planned.report = False
    elif case == "unverified":
        planned.report["verified"] = 1
    elif case == "other":
        planned.report["id"] = "snapshot-" + "f" * 32
    elif case == "hash":
        planned.report["sha256"] = "d" * 64
    elif case == "sequence":
        planned.report["sequence"] += 1
    elif case == "tampered":
        planned.archive.write_bytes(b"X" * planned.archive.stat().st_size)
    elif case == "stale":
        (planned.folder / "latest.json").unlink()
    elif case == "missing-file":
        planned.archive.unlink()
    else:
        planned.old = replace(
            planned.old, generation="a" * 64 + "/2026-12-30T01:00:00Z"
        )
        planned.current = planned.old
    with pytest.raises((AdminError, OSError, ValueError)):
        planned.run()
    assert not planned.notices and not planned.steps


@pytest.mark.parametrize(
    "probe",
    [
        {"backup_running": True},
        {"automatic_backups_disabled": False},
        {"backup_adapter": "other"},
        {"main_thread": False},
    ],
)
def test_unready_core_never_warns(planned, probe):
    planned.probe = probe
    with pytest.raises(ConsoleError):
        planned.run()
    assert not planned.notices and not planned.steps


@pytest.mark.parametrize(
    "fault",
    [
        "timeout",
        "boot",
        "receipt",
        "duplicate",
        "container",
        "archive",
        "bad-op",
        "other-count",
    ],
)
def test_countdown_refuses_uncertain_result_or_changed_binding(planned, fault):
    def after(receipt):
        if receipt["seconds_before"] != 60:
            return
        if fault == "timeout":
            raise TimeoutError()
        if fault == "boot":
            planned.boot = "9" * 32
        if fault == "receipt":
            receipt["seconds_before"] = 10
        if fault == "duplicate":
            receipt["replayed"] = True
        if fault == "container":
            planned.current = planned.new
        if fault == "archive":
            planned.archive.unlink()
        if fault == "bad-op":
            receipt["operation"] = "9" * 32
        if fault == "other-count":
            receipt["delivered"] = -1

    planned.after_notice = after
    with pytest.raises((TimeoutError, FileNotFoundError, AdminError, ConsoleError)):
        planned.run()
    assert len(planned.notices) == (5 if fault == "archive" else 3)
    assert not planned.steps


@pytest.mark.parametrize("failed", STEPS)
@pytest.mark.parametrize("fault", ["timeout", "no-ack"])
def test_no_repeat_and_no_later_action_on_failure(planned, failed, fault):
    def error(name):
        if name != failed:
            return True
        if fault == "timeout":
            raise TimeoutError()
        return None

    planned.after_step = error
    with pytest.raises((TimeoutError, AdminError)):
        planned.run()
    assert [name for name, _ in planned.steps] == list(STEPS[: STEPS.index(failed) + 1])


@pytest.mark.parametrize(
    "fault",
    [
        "not-stopped",
        "restarted-early",
        "old-boot",
        "old-container-start",
        "replaced",
        "not-ready",
    ],
)
def test_gate_remains_closed_on_wrong_restart(planned, fault):
    def after(name):
        if name == "stop" and fault == "not-stopped":
            planned.current = planned.old
        if name == "maintain" and fault == "restarted-early":
            planned.current = planned.new
        if name == "start_and_verify":
            if fault == "old-boot":
                planned.boot = "b" * 32
            if fault == "old-container-start":
                planned.current = planned.old
            if fault == "replaced":
                planned.current = replace(
                    planned.new, generation="f" * 64 + "/2026-11-23T03:05:00Z"
                )
            if fault == "not-ready":
                planned.probe = {"backup_running": True}
        return True

    planned.after_step = after
    with pytest.raises((AdminError, ConsoleError)):
        planned.run()
    assert all(name != "reopen" for name, _ in planned.steps)


@pytest.mark.parametrize("seconds", [-1, 901])
def test_future_or_expired_zip_blocks_warnings(planned, hybrid_job, seconds):
    hybrid_job.now += timedelta(seconds=seconds)
    with pytest.raises(AdminError):
        planned.run()
    assert not planned.notices and not planned.steps


def test_zip_fresh_at_admission_does_not_expire_during_countdown(planned, hybrid_job):
    hybrid_job.now += timedelta(seconds=899)
    assert planned.run() == planned.new


def test_disappearing_archive_during_close_blocks_stop(planned):
    def after(name):
        if name == "close":
            planned.archive.unlink()
        return True

    planned.after_step = after
    with pytest.raises(FileNotFoundError):
        planned.run()
    assert planned.steps == [("close", 300)]
