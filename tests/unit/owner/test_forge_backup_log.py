"""Verify new Forge broadcast evidence without a live Minecraft server."""

import pytest

from omk.labs.recovery.recovery_console import BACKUP_CHAT
from omk.owner import (
    forge_backup_log as log,
    hourly_backups as hb,
)
from tests.fixtures.unit.owner.dj2_hybrid import hybrid_job_fixture  # noqa: F401


@pytest.mark.parametrize(
    "case", ["dj2", "cte2", "chat", "old", "rotate", "lost", "partial"]
)
def test_scoped_broadcast_confirmation(tmp_path, monkeypatch, capsys, case):
    path = tmp_path / "logs/latest.log"
    path.parent.mkdir()
    message = BACKUP_CHAT["started"][4:]
    dj2 = (
        "[2026-01-03 02:50:00.001] [RCON Client #21/INFO] "
        "[net.minecraft.server.dedicated.DedicatedServer]: [§rRcon§r] §r"
        + message
        + "§r\n"
    )
    cte2 = (
        "[03Jan2026 02:50:00.001] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: [Rcon] "
        + message
        + "\n"
    )
    path.write_text(dj2, encoding="utf-8")
    calls = []
    monkeypatch.setattr(log.time, "sleep", lambda _: None)

    def send(text):
        calls.append(text)
        if case == "rotate":
            path.rename(path.with_suffix(".old"))
            path.write_text(dj2, encoding="utf-8")
        with path.open("a", encoding="utf-8") as stream:
            stream.write(
                {
                    "old": "",
                    "chat": "[chat] " + dj2,
                    "partial": cte2.rstrip(),
                    "cte2": cte2,
                }.get(case, dj2)
            )
        if case == "lost":
            raise TimeoutError("private message")
        return ""

    log.notify_forge(send, "started", tmp_path)
    assert calls == [BACKUP_CHAT["started"]]
    result = capsys.readouterr()
    assert ("confirmed: started" in result.out) == (case in ("dj2", "cte2", "lost"))
    assert ("unconfirmed" in result.err) == (case not in ("dj2", "cte2", "lost"))
    assert "private message" not in result.err


def test_lost_notices_do_not_abort_or_duplicate_snapshot(
    hybrid_job, monkeypatch, capsys
):
    job = hybrid_job
    original = hb.command

    def send(endpoint, password, text, *, timeout):
        response = original(endpoint, password, text, timeout=timeout)
        if text.startswith("say "):
            raise TimeoutError
        return response

    monkeypatch.setattr(hb, "command", send)
    assert job.run() and len(job.captures) == 1
    assert job.calls == [
        BACKUP_CHAT["started"],
        "save-all flush",
        BACKUP_CHAT["complete"],
    ]
    assert capsys.readouterr().err.count("unconfirmed") == 2
