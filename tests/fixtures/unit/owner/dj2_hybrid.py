"""Small DJ2 hybrid job with a real ZIP store and no live Minecraft or network."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from omk.owner import (
    dj2_hybrid,
    hourly_backups as hourly,
)
from tests.fixtures.unit.owner.operator_commands import config

CONFIRMED = (
    "Saving...Flushing all saves...Flushing completedSaved the world"
    "\nOMK_DJ2_SAVE_V1 main_thread=true"
)


@pytest.fixture(name="hybrid_job")
def hybrid_job_fixture(tmp_path, monkeypatch):
    """Provide an isolated world, controllable clock, command log and writer."""
    settings, path = config(tmp_path)
    world = tmp_path / "dj2-world"
    world.mkdir()
    level = world / "level.dat"
    level.write_bytes(b"fixture")
    folder = hourly._path(settings, "dj2")
    job = SimpleNamespace(
        settings=settings,
        path=path,
        world=world,
        level=level,
        folder=folder,
        calls=[],
        roster="There are 1/20 players online: Fixture (11111111-1111-1111-1111-111111111111)",
        logs=Mock(return_value=""),
        started="2026-11-22T00:00:00Z",
        captures=[],
        reply=CONFIRMED,
        running=True,
        now=datetime(2026, 11, 23, 1, tzinfo=UTC),
        step=timedelta(minutes=30),
    )

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return job.now.astimezone(tz)

    def send(_endpoint, _password, text, *, timeout):
        job.calls.append(text)
        if text == "list uuids":
            assert timeout == 8
            if isinstance(job.roster, Exception):
                raise job.roster
            return job.roster
        if text == "save-all flush":
            assert timeout == 60
            if isinstance(job.reply, Exception):
                raise job.reply
            return job.reply
        assert text.startswith("say ") and timeout == 8
        return ""

    def publish(parent, snapshot, files):
        assert parent == folder
        assert snapshot == folder / "snapshot-input"
        assert files["dj2-world/level.dat"]["bytes"] == len(job.level.read_bytes())
        job.captures.append((snapshot / "dj2-world/level.dat").read_bytes())
        return {
            "id": f"{len(job.captures):064x}",
            "count": min(len(job.captures), 13),
            "bytes": sum(v["bytes"] for v in files.values()),
            "mirror_ready": True,
        }

    job.publish = Mock(side_effect=publish)
    job.run = lambda: hourly.run(settings, "dj2", hybrid=True)
    job.read = lambda filename: hourly._read(settings, folder / filename)
    for module, name, value in (
        (hourly.ingress, "operations_clear", None),
        (hourly.backups, "local_engine", None),
        (hourly.backups, "target_for", {"container": "synthetic"}),
        (hourly.maintenance, "binding", {}),
        (hourly.maintenance, "credential", ("local", "fixture")),
        (hourly, "_world_path", world),
    ):
        monkeypatch.setattr(module, name, lambda *a, value=value: value)
    monkeypatch.setattr(
        hourly.maintenance,
        "snapshot",
        lambda *_: {"running": job.running, "started": job.started},
    )
    monkeypatch.setattr(hourly, "POLICY", replace(hourly.POLICY, reserve_bytes=1))
    monkeypatch.setattr(hourly.backups, "docker", job.logs)
    monkeypatch.setattr(hourly, "command", send)
    monkeypatch.setattr(hourly, "datetime", Clock)
    monkeypatch.setattr(dj2_hybrid, "datetime", Clock)
    monkeypatch.setattr(dj2_hybrid, "publish_restic", job.publish)
    return job
