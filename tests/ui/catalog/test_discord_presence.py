"""Check actual local IPC and its connection to the launcher's game lifecycle."""

import json
import os
from struct import Struct
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QObject

from launcher.controller import InstallationResult
from launcher.discord_presence import DiscordPresence
from launcher.game import GameProcess
from tests.fixtures.ui.catalog.discord_presence import local_discord
from tests.fixtures.ui.catalog.game_launch import game_launch_window

__all__ = ["game_launch_window", "local_discord"]

_ID = "123456789012345678"
_SIGNAL_TIMEOUT = 10000


def test_game_presence_clears_before_game_diagnostics_finish(
    qtbot, local_discord, game_launch_window, tmp_path
):
    window = game_launch_window
    presence = DiscordPresence(window, _ID, "0.3.7")
    window.discord_presence = presence
    local_discord.listen()
    process = Mock(pid=os.getpid())
    process.poll.return_value = None
    game = GameProcess(process, tmp_path / "game.log", tmp_path)
    result = InstallationResult(SimpleNamespace(version="2.23.4"), tmp_path, game)
    try:
        window._installed("dj2", result)
        assert window.isHidden()
        qtbot.waitUntil(lambda: len(local_discord.frames) == 1, timeout=_SIGNAL_TIMEOUT)
        opcode, frame = local_discord.frames[0]
        assert opcode == 0 and json.loads(frame) == {"v": 1, "client_id": _ID}
        local_discord.send(Struct("<II").pack(3, 4) + b"ping")
        qtbot.waitUntil(
            lambda: (4, b"ping") in local_discord.frames, timeout=_SIGNAL_TIMEOUT
        )
        ready = local_discord.ready()
        local_discord.send(ready[:5])
        qtbot.wait(20)
        assert local_discord.activities == []
        local_discord.send(ready[5:])
        qtbot.waitUntil(
            lambda: len(local_discord.activities) == 1, timeout=_SIGNAL_TIMEOUT
        )
        assert local_discord.activities[0] == {
            "pid": process.pid,
            "activity": {
                "type": 0,
                "buttons": [
                    {
                        "label": "Скачать лаунчер",
                        "url": "https://github.com/omkality/omkalitycraft/releases/tag/launcher-v0.3.7",
                    }
                ],
            },
        }
        process.poll.return_value = 0
        window._poll_game()
        assert window.isHidden() and not game.diagnostics_done.is_set()
        qtbot.waitUntil(
            lambda: len(local_discord.activities) == 2, timeout=_SIGNAL_TIMEOUT
        )
        assert local_discord.activities[-1] == {"pid": process.pid, "activity": None}
        game.diagnostics_done.set()
        window._poll_game()
        assert window.isVisible()
    finally:
        presence.stop()


def test_reaches_discord_opened_after_the_game_and_links_preview_to_stable(
    qtbot, local_discord
):
    parent = QObject()
    presence = DiscordPresence(parent, _ID, "0.3.8-dev.1")
    try:
        presence.start(os.getpid())
        qtbot.wait(100)
        local_discord.listen()
        qtbot.waitUntil(lambda: len(local_discord.frames) == 1, timeout=_SIGNAL_TIMEOUT)
        local_discord.send(local_discord.ready())
        qtbot.waitUntil(
            lambda: len(local_discord.activities) == 1, timeout=_SIGNAL_TIMEOUT
        )
        assert local_discord.activities[0]["activity"]["buttons"][0]["url"] == (
            "https://github.com/omkality/omkalitycraft/releases/latest"
        )
    finally:
        presence.stop()
