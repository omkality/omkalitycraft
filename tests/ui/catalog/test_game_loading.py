"""Loading feedback shares one game process and never takes focus or clicks."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QRect, Qt

from launcher.controller import InstallationResult
from launcher.game import GameProcess
from launcher.pack.dj2_startup import Dj2Startup
from launcher.ui import game_loading
from launcher.ui.macos_game_window import GameFrame
from tests.fixtures.ui.catalog.game_launch import game_launch_window

__all__ = ["game_launch_window"]


@pytest.mark.parametrize("finish", ["menu", "exit", "timeout"])
def test_loading_follows_game_only_and_cleans_up(
    game_launch_window, tmp_path, monkeypatch, finish
):
    window = game_launch_window
    process = Mock(pid=1234)
    process.poll.return_value = None
    game = GameProcess(process, tmp_path / "log", tmp_path, startup=Dj2Startup())
    frame = Mock(return_value=GameFrame(QRect(0, 61, 1512, 834)))
    monkeypatch.setattr(game_loading, "front_game_frame", frame)
    result = InstallationResult(SimpleNamespace(version="2.23.4"), tmp_path, game)
    window.installation.completed.emit("dj2", result)
    indicator = window._game_loading
    assert indicator is not None
    indicator._sync()
    assert indicator.isVisible() and window.isHidden()
    assert indicator.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert indicator.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert indicator.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    frame.assert_called_with(1234)
    _check_animation(indicator, monkeypatch)

    frame.return_value = None
    indicator._sync()
    assert indicator.isHidden() and not indicator._animation.isActive()
    game.observe("[00:00:01] [Client thread/INFO] [jei]: Starting JEI...")
    change = Mock()
    monkeypatch.setattr(game_loading, "follow_exclusive_display", change)
    frame.return_value = GameFrame(QRect(0, 32, 490, 272), True)
    indicator._sync()
    assert (
        indicator.isVisible() and indicator.width() <= 490 and indicator.height() <= 272
    )
    change.assert_called_once_with(int(indicator.winId()), True)
    assert indicator._stage == game.startup.stage > 0
    if finish == "menu":
        game.observe(
            "[00:00:02] [Client thread/INFO] [VintageFix]: Game launch took 220 seconds"
        )
    elif finish == "exit":
        process.poll.return_value = 1
    else:
        indicator._start -= game_loading._MAX_SECONDS
    indicator._sync()
    assert indicator.isHidden() and not indicator._timer.isActive()
    assert window.isHidden()
    process.poll.return_value = 0
    game.diagnostics_done.set()
    window._poll_game()
    assert window._game_loading is None and window.isVisible()


def _check_animation(indicator, monkeypatch):
    assert indicator._animation.isActive() and indicator._animation.interval() <= 17
    frame = indicator.grab().toImage()
    assert indicator.width() == 1512 and indicator.height() == 834
    assert frame.pixelColor(8, 8).name() == "#000000"
    assert frame.pixelColor(frame.width() - 9, frame.height() - 9).name() == "#000000"
    dirty = []
    with monkeypatch.context() as patch:
        patch.setattr(indicator, "update", lambda *args: dirty.append(QRect(*args)))
        indicator._animate()
        icon, bar = dirty
        assert icon.contains(indicator.width() // 2, indicator.height() // 2 - 95)
        assert bar.contains(indicator.width() // 2, indicator.height() // 2 + 119)
    now = indicator._start
    with monkeypatch.context() as patch:
        patch.setattr(game_loading, "time", SimpleNamespace(monotonic=lambda: now))
        still = indicator.grab().toImage()
        patch.setattr(game_loading.time, "monotonic", lambda: now + 0.5)
        assert still != indicator.grab().toImage()
