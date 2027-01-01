"""Start in a decorated work-area window and request a native maximize when possible."""

import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from launcher import window_win32, window_x11

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from launcher.releases import Release


@dataclass
class _Screen:
    # Only plain numbers cross from Qt's GUI thread to the installation worker.
    size: tuple[int, int] | None = None


_screen = _Screen()


def observe_screen(app: QApplication) -> None:
    """Snapshot the current primary work area on the GUI thread before starting a game."""
    _screen.size = None
    try:
        platform = app.platformName()
        screen = app.primaryScreen()
        if platform not in {"cocoa", "windows", "xcb", "wayland"} or screen is None:
            return
        work = screen.availableGeometry()
        style = app.style()
        caption = style.pixelMetric(style.PixelMetric.PM_TitleBarHeight)
        # Cocoa's window API expects points, including on Retina. X11 and Win32
        # clients take pixels, while native Wayland clients take surface coordinates.
        scale = screen.devicePixelRatio() if platform in {"xcb", "windows"} else 1
        width = round(work.width() * scale)
        height = round((work.height() - caption) * scale)
    except RuntimeError, ValueError, OverflowError:
        return  # A screen can disappear between primaryScreen() and the read.
    if caption >= 0 and 320 <= width <= 32767 and 240 <= height <= 32767:
        _screen.size = (width, height)


def window_arguments(release: Release) -> list[str]:
    """Supply initial client-area dimensions for engines with size arguments."""
    size = _screen.size
    if size is None or release.pack_id not in {"dj2", "cte2", "pumpkin", "horizon"}:
        return []
    width, height = size
    return ["--width", str(width), "--height", str(height)]


def _watch(
    process: subprocess.Popen,
    maximize: Callable[[int, set[int]], None],
    count: int,
) -> None:
    seen: set[int] = set()
    deadline = time.monotonic() + 60
    while process.poll() is None and time.monotonic() < deadline:
        maximize(process.pid, seen)
        if len(seen) >= count:
            break
        time.sleep(0.5)


def _maximize(process: subprocess.Popen, count: int) -> None:
    try:
        if sys.platform == "win32":
            _watch(process, window_win32.maximize, count)
        else:
            with window_x11.window_manager() as maximize:
                _watch(process, maximize, count)
    except OSError, AttributeError:
        # No supported window manager. Keep the engine's initial size.
        return


def maximize_game_window(process: subprocess.Popen, release: Release) -> None:
    """Request a one-off maximize on each game window, never on a launcher or helper."""
    if sys.platform != "win32" and not (
        sys.platform.startswith("linux") and os.environ.get("DISPLAY")
    ):
        return
    if release.pack_id not in {"dj2", "cte2", "pumpkin", "horizon"}:
        return
    # Horizon replaces its startup window. Forge can do the same with early display.
    count = 2 if release.pack_id in {"horizon", "cte2"} else 1
    threading.Thread(
        target=_maximize, args=(process, count), name="game-window", daemon=True
    ).start()
