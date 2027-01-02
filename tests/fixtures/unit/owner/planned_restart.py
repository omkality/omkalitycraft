"""A real DJ2 ZIP, a simulated Core transport and an in-memory service clock."""

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from omk.labs.recovery.recovery_console import ConsoleConfig
from omk.owner import hourly_backups
from omk.owner.maintenance import (
    maintenance_console,
    planned_restart as restart,
)
from omk.owner.server_power import Snapshot

STEPS = ("close", "stop", "maintain", "start_and_verify", "reopen")


@pytest.fixture(name="planned")
def planned_fixture(monkeypatch, hybrid_job):
    job = hybrid_job
    report = hourly_backups.run(job.settings, "dj2", manual=True)
    old = Snapshot(True, "a" * 64 + "/2026-11-22T00:00:00.123456789Z")
    new = Snapshot(True, "a" * 64 + "/2026-11-23T03:05:00.000000000Z")
    state = SimpleNamespace(
        old=old,
        new=new,
        current=old,
        boot="b" * 32,
        next_boot="c" * 32,
        report=report,
        config=job.settings,
        folder=job.folder,
        archive=job.folder / "store" / report["id"] / "archive.zip",
        now=0,
        notices=[],
        commands=[],
        steps=[],
        progress=[],
        delivered=2,
        lag=0,
        after_notice=lambda *_: None,
        after_step=lambda *_: True,
        probe={},
    )

    monkeypatch.setattr(restart, "datetime", hourly_backups.datetime)

    def sleep(seconds):
        job.now += timedelta(seconds=seconds + state.lag)
        state.now += seconds + state.lag

    def send(_endpoint, _secret, text):
        state.commands.append(text)
        assert text.isascii() and text.startswith("list omk-maintenance ")
        result = {"schema": 1, "boot": state.boot, "main_thread": True}
        suffix = text.removeprefix("list omk-maintenance ")
        if suffix == "probe":
            result.update(
                backup_adapter=restart.ADAPTER,
                automatic_backups_disabled=True,
                backup_running=False,
            )
            result.update(state.probe)
        elif suffix == "operators":
            result.update(operator_count=0)
        else:
            name, boot, op, seconds = suffix.split()
            assert name == "warn" and boot == state.boot
            state.notices.append((int(seconds), state.now))
            result.update(
                operation=op,
                seconds_before=int(seconds),
                replayed=False,
                delivered=state.delivered,
            )
            state.after_notice(result)
        return "OMK_MAINTENANCE_V1 " + json.dumps(result)

    def perform(name):
        state.steps.append((name, state.now))
        if name == "stop":
            state.current = Snapshot(False, old.generation)
        if name == "start_and_verify":
            state.current = state.new
            state.boot = state.next_boot
        return state.after_step(name)

    def run():
        with restart.admin_backups.locked(state.config):
            return restart.run_planned_restart(
                state.config,
                state.old,
                backup=state.report,
                progress=state.progress.append,
                **{name: lambda name=name: perform(name) for name in STEPS},
            )

    runtime = SimpleNamespace(unit=None, snapshot=lambda: state.current)
    monkeypatch.setattr(restart, "ManagedPower", lambda *a: runtime)
    monkeypatch.setattr(restart, "operations_clear", lambda *_: None)
    monkeypatch.setattr(restart, "sleep", sleep)
    monkeypatch.setattr(restart, "monotonic", lambda: state.now)
    monkeypatch.setattr(maintenance_console, "command", send)
    endpoint = ConsoleConfig(25577, "credential.json")
    monkeypatch.setattr(
        restart.admin_maintenance, "credential", lambda *_: (endpoint, "fixture-value")
    )
    state.run = run
    return state
