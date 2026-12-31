"""Profile-specific capture harness with isolated roots and fake game transports."""

import os
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from omk.backups import dj2_restic
from omk.owner import (
    hourly_backups as hb,
    native_hybrid as nh,
)
from tests.fixtures.unit.owner.operator_commands import config


@pytest.fixture(name="native_job", params=["horizon", "cte2"])
def native_job_fixture(tmp_path, request, monkeypatch):
    """Provide a fake running profile and a checked real ZIP store."""
    server = request.param
    settings, _ = config(tmp_path)
    root = tmp_path.resolve() / server
    world = root / "world"
    world.mkdir(parents=True)
    (world / "level.dat").write_bytes(b"old")
    endpoint = SimpleNamespace(adapter=nh.PROFILES[server])
    settings.servers[server] = root
    settings.game_consoles[server] = endpoint
    filename = (
        "simplebackups/world_2026-01-02_01-01-01.zip"
        if server == "cte2"
        else "backups/2026-01-02_01-01-01-auto.zip"
    )
    source = root / filename
    source.parent.mkdir()
    with ZipFile(source, "w") as archive:
        archive.writestr("world/level.dat", b"native")
        if server == "horizon":
            archive.writestr("server.toml", b"private")
    job = SimpleNamespace(
        cfg=settings,
        server=server,
        root=root,
        folder=hb._path(settings, server),
        world=world,
        source=source,
        commands=[],
        published=[],
        now=datetime(2026, 1, 3, 2, 50, tzinfo=UTC),
        error=False,
        identity="initial",
        restart=False,
    )

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return job.now.astimezone(tz)

    def send(text):
        job.commands.append(text)
        if text.startswith("say "):
            return "[Not Secure] [Server] " + text[4:]
        assert text == "save-all flush"
        if job.error:
            raise TimeoutError
        if job.restart:
            job.identity = "changed"
        return "Saved the game"

    def publish(folder, snapshot, files, *, profile):
        assert profile == server and folder == job.folder / "restic"
        assert files["world/level.dat"]["bytes"] > 0
        job.inventory = set(files)
        job.published.append((snapshot / "world/level.dat").read_bytes())
        return {
            "id": f"{len(job.published):064x}",
            "bytes": 3,
            "count": len(job.published),
            "keep": 145,
            "mirror_ready": True,
        }

    monkeypatch.setattr(nh, "datetime", Clock)
    job.real_identity = nh._identity
    monkeypatch.setattr(nh, "operations_clear", lambda *_: None)
    monkeypatch.setattr(nh, "_identity", lambda *_: job.identity)
    monkeypatch.setattr(nh, "game_credential", lambda *_: (endpoint, "fake"))
    monkeypatch.setattr(nh, "command", lambda e, t, text, **kw: send(text))
    if server == "pumpkin":
        _pumpkin(job, monkeypatch)
    monkeypatch.setattr(
        nh.horizon_console,
        "_request",
        lambda e, t, m, p, **kw: {"output": [send(p["line"])]},
    )
    monkeypatch.setattr(dj2_restic, "publish", publish)
    monkeypatch.setattr(hb, "POLICY", replace(hb.POLICY, reserve_bytes=1))
    job.run = lambda: nh.run(settings, server)
    return job


def _pumpkin(job, monkeypatch):
    world = job.world

    def msmp(_endpoint, _secret, method, params, **kwargs):
        job.commands.append((method, params))
        if method == "minecraft:server/save":
            if job.restart:
                job.identity = "changed"
            if not job.error:
                before = (world / "level.dat").stat().st_mtime_ns
                os.utime(world / "level.dat", ns=(before, before + 1_000_000_000))
        return True

    monkeypatch.setattr(nh.game_adapter, "_msmp", msmp)
    monkeypatch.setattr(nh.pumpkin_backup, "invocation_log", lambda _: "")
