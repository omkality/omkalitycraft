import os
import socket

import pytest

from launcher.game_presence import GameActivity, GamePresence
from launcher.releases import Release


@pytest.mark.parametrize(
    ("pack", "ui_thread", "audio_thread"),
    [
        ("dj2", "Client thread", "Sound Library Loader"),
        ("cte2", "Render thread", "Render thread"),
        ("pumpkin", "Render thread", "Render thread"),
    ],
)
def test_java_presence_waits_for_join_and_clears_after_socket_closes(
    pack, ui_thread, audio_thread
):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        host, port = server.getsockname()
        presence = GamePresence(
            Release(
                pack,
                "1",
                "1",
                "windows-x64",
                (),
                {
                    "client_defaults": {
                        "servers": [
                            {"id": pack, "name": pack, "address": f"{host}:{port}"}
                        ]
                    }
                },
                "",
                {},
            )
        )
        pid = os.getpid()
        presence.observe(f"[12:00:00] [{audio_thread}/INFO]: Sound engine started")
        presence.observe(f"[12:00:00] [{ui_thread}/INFO]: Loaded 100 advancements")
        assert presence.activity(pid) == GameActivity("В меню Minecraft")
        presence.observe(f"[12:00:01] [{ui_thread}/INFO]: Connecting to {host}, {port}")
        assert presence.activity(pid) == GameActivity("Подключается к серверу")
        with socket.create_connection((host, port), timeout=1):
            presence.observe(f"[12:00:02] [{ui_thread}/INFO]: Loaded 10 advancements")
            assert presence.activity(pid).server == pack
        assert presence.activity(pid) == GameActivity("В меню Minecraft")


def test_horizon_presence_interprets_only_fixed_client_states():
    presence = GamePresence(Release("horizon", "1", "1", "linux-x64", (), {}, "", {}))
    pid = os.getpid()
    presence.observe("Horizon: first frame after 1.0 seconds")
    assert presence.activity(pid) == GameActivity("В клиенте Horizon")
    presence.observe("OmkalityCraft presence: menu")
    assert presence.activity(pid) == GameActivity("В меню Minecraft")
    presence.observe("OmkalityCraft presence: connecting")
    assert presence.activity(pid) == GameActivity("Подключается к серверу")
    presence.observe("OmkalityCraft presence: project")
    assert presence.activity(pid).server == "horizon"
    presence.observe("OmkalityCraft presence: private.example:25565")
    assert presence.activity(pid).server == "horizon"
    presence.observe("OmkalityCraft presence: remote")
    assert presence.activity(pid) == GameActivity("Играет на другом сервере")
    presence.observe("OmkalityCraft presence: solo")
    assert presence.activity(pid) == GameActivity("В одиночном мире")


def test_java_singleplayer_returns_to_menu():
    presence = GamePresence()
    pid = os.getpid()
    presence.observe(
        "[12:00:02] [Server thread/INFO]: Starting integrated minecraft server version 1.20.1"
    )
    assert presence.activity(pid) == GameActivity("В одиночном мире")
    presence.observe("[12:00:04] [Server thread/INFO]: Stopping server")
    assert presence.activity(pid) == GameActivity("В меню Minecraft")
