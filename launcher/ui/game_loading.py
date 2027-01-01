"""Non-activating loading indicator for legacy game windows on macOS."""

import math
import time
from typing import override

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPaintEvent,
    QPixmap,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import QWidget

from launcher.game import GameProcess
from launcher.pack.dj2_startup import STAGES
from launcher.paths import DJ2_GAME_ICON
from launcher.ui.macos_game_window import follow_exclusive_display, front_game_frame

_WIDTH, _HEIGHT = 700, 420
# A changed game log must never leave the indicator over the menu indefinitely.
_MAX_SECONDS = 12 * 60


def _font(size: int, family: str = "Rubik") -> QFont:
    font = QFont(family, -1, QFont.Weight.Bold)
    font.setPixelSize(size)
    return font


class GameLoading(QWidget):
    """Paint a click-through indicator only while the launched game is in front."""

    def __init__(self, parent: QWidget, game: GameProcess):
        flags = Qt.WindowType
        super().__init__(
            parent,
            flags.Tool
            | flags.FramelessWindowHint
            | flags.WindowDoesNotAcceptFocus
            | flags.WindowTransparentForInput
            | flags.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self._exclusive = False
        self._icon = QPixmap(str(DJ2_GAME_ICON))
        self._game = game
        self._start = time.monotonic()
        self._stage = 0
        self._seconds = 0
        self._animation = QTimer(self)
        self._animation.setTimerType(Qt.TimerType.PreciseTimer)
        self._animation.timeout.connect(self._animate)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._sync)
        self._timer.start(160)

    def stop(self) -> None:
        """Stop tracking the process before the launcher becomes visible again."""
        self._timer.stop()
        self._animation.stop()
        self.hide()

    def _sync(self) -> None:
        startup = self._game.startup
        if (
            startup is None
            or self._game.poll() is not None
            or time.monotonic() - self._start >= _MAX_SECONDS
        ):
            self.stop()
            return
        stage = startup.stage
        if stage >= len(STAGES):
            self.stop()
            return
        frame = front_game_frame(self._game.process.pid)
        if not frame or frame.content.width() < 320 or frame.content.height() < 200:
            self._animation.stop()
            self.hide()
            return
        if self.geometry() != frame.content:
            self.setGeometry(frame.content)
        show = not self.isVisible()
        if show:
            self.show()
            self._animation.start(16)
        if self._exclusive != frame.exclusive or (show and frame.exclusive):
            follow_exclusive_display(int(self.winId()), frame.exclusive)
            self._exclusive = frame.exclusive
        seconds = int(time.monotonic() - self._start)
        if (self._stage, self._seconds) != (stage, seconds):
            self._stage, self._seconds = stage, seconds
            self.update()

    def _layout(self) -> QTransform:
        scale = min(1.0, self.width() / _WIDTH, self.height() / _HEIGHT)
        x = (self.width() - _WIDTH * scale) / 2
        y = (self.height() - _HEIGHT * scale) / 2
        return QTransform.fromTranslate(x, y).scale(scale, scale)

    def _animate(self) -> None:
        # Keep both animated areas on the same clock. Do not query Cocoa per frame.
        layout = self._layout()
        self.update(layout.mapRect(QRect(304, 60, 92, 116)))
        self.update(layout.mapRect(QRect(142, 323, 416, 12)))

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        elapsed = time.monotonic() - self._start
        with QPainter(self) as painter:
            # Minecraft changes its clear color midway through startup.
            painter.fillRect(self.rect(), Qt.GlobalColor.black)
            painter.setWorldTransform(self._layout())
            glow = QRadialGradient(350, 179, 172)
            glow.setColorAt(0, QColor("#17293c"))
            glow.setColorAt(0.65, QColor("#050a10"))
            glow.setColorAt(1, QColor("#000000"))
            painter.save()
            painter.translate(350, 0)
            painter.scale(1.65, 1.0)
            painter.translate(-350, 0)
            painter.fillRect(0, 0, _WIDTH, _HEIGHT, glow)
            painter.restore()

            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(
                QRectF(312, 76 + 8 * math.sin(elapsed * 2.4), 76, 84),
                self._icon,
                QRectF(self._icon.rect()),
            )
            painter.setPen(QColor("#eaf3fb"))
            painter.setFont(_font(32))
            align = Qt.AlignmentFlag
            painter.drawText(0, 182, _WIDTH, 40, align.AlignCenter, "OMKALITYCRAFT")
            painter.setPen(QColor("#a1b5c8"))
            painter.setFont(_font(15, "Monocraft"))
            painter.drawText(0, 227, _WIDTH, 24, align.AlignCenter, "Divine Journey 2")

            left, width = 145, 410
            painter.setPen(QColor("#dbe7f2"))
            painter.setFont(_font(16))
            painter.drawText(
                left, 290, width, 24, align.AlignVCenter, STAGES[self._stage]
            )
            minutes, seconds = divmod(int(elapsed), 60)
            painter.setPen(QColor("#a1b5c8"))
            painter.setFont(_font(15, "Monocraft"))
            painter.drawText(
                left,
                290,
                width,
                24,
                align.AlignRight | align.AlignVCenter,
                f"{minutes}:{seconds:02}",
            )
            for i in range(len(STAGES)):
                x = left + round(i * (width + 4) / len(STAGES))
                end = left + round((i + 1) * (width + 4) / len(STAGES)) - 4
                color = QColor("#c3dff7" if i <= self._stage else "#232e3b")
                if i == self._stage:
                    color.setAlphaF(0.65 + 0.3 * math.sin(elapsed * 3))
                painter.fillRect(x, 326, end - x, 6, color)
