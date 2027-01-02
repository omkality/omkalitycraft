import asyncio
import sys
from pathlib import Path

import pytest

from omk.deployment import minecraft_maintenance, planned_gate
from omk.deployment.ingress_template import MAINTENANCE_SOCKET

CONFIG = b"""global
    maxconn 128
defaults
    mode tcp
frontend omk_game
    bind 127.0.0.1:20000
    tcp-request connection reject if { sc_conn_cur(0) gt 8 }
    default_backend dj2
backend dj2
    server forge 127.0.0.1:20001
"""


def test_route_preserves_frontend_and_never_targets_another_game():
    closed = planned_gate.closed_route(CONFIG, game_port=20001)
    assert closed == CONFIG.replace(
        b"server forge 127.0.0.1:20001",
        f"server maintenance unix@{MAINTENANCE_SOCKET}".encode(),
    )
    for invalid in (
        closed,
        CONFIG.replace(b"20001", b"20002"),
        CONFIG.replace(b"127.0.0.1", b"0.0.0.0"),
        CONFIG + b"    server second 127.0.0.1:20003\n",
        CONFIG.replace(b"    bind", b"    use_backend another\n    bind"),
        CONFIG.replace(b"backend dj2", b"backend other"),
    ):
        with pytest.raises(ValueError):
            planned_gate.closed_route(invalid, game_port=20001)


@pytest.mark.skipif(sys.platform == "win32", reason="Unix maintenance socket")
def test_responder_both_handshakes_and_frontend_status(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    reason = tmp_path / "reason"
    reason.write_text("maintenance")

    async def probe():
        # Use a relative path to fit macOS's short Unix address limit.
        async with await minecraft_maintenance.listen(Path("notice.sock"), reason):
            await planned_gate.verify_responder("notice.sock")
            reason.write_text("offline")
            with pytest.raises(ValueError, match="not confirmed"):
                await planned_gate.verify_responder("notice.sock")
        reason.write_text("maintenance")

        async def handler(reader, writer):
            try:
                await minecraft_maintenance._respond(reader, writer, reason)
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(handler, "127.0.0.1", 0) as server:
            await planned_gate.verify_closed(*server.sockets[0].getsockname())

    asyncio.run(probe())
