"""Non-activating loading indicator for legacy game windows on macOS."""

import math
import time
from typing import override

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPaintEvent, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

from launcher.game import GameProcess
from launcher.pack.dj2_startup import STAGES
from launcher.paths import DJ2_GAME_ICON
from launcher.ui.macos_game_window import front_game_rect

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
        rect = front_game_rect(self._game.process.pid)
        if not rect or rect.width() < 320 or rect.height() < 240:
            self._animation.stop()
            self.hide()
            return
        # Keep the title bar accessible. Cocoa and Qt both use points on Retina.
        frame = rect.adjusted(0, 28, 0, 0)
        scale = min(1.0, frame.width() / _WIDTH, frame.height() / _HEIGHT)
        target = QRect(0, 0, int(_WIDTH * scale), int(_HEIGHT * scale))
        target.moveCenter(frame.center())
        if self.geometry() != target:
            self.setGeometry(target)
        if not self.isVisible():
            self.show()
            self._animation.start(16)
        seconds = int(time.monotonic() - self._start)
        if (self._stage, self._seconds) != (stage, seconds):
            self._stage, self._seconds = stage, seconds
            self.update()

    def _animate(self) -> None:
        # Paint the block and the pulsing stage together without querying Cocoa per frame.
        scale = self.width() / _WIDTH
        self.update(
            int(304 * scale), int(60 * scale), round(92 * scale), round(116 * scale)
        )

        self.update(
            int(142 * scale), int(323 * scale), round(416 * scale), round(12 * scale)
        )

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        elapsed = time.monotonic() - self._start
        with QPainter(self) as painter:
            painter.setWindow(0, 0, _WIDTH, _HEIGHT)
            painter.fillRect(QRect(0, 0, _WIDTH, _HEIGHT), Qt.GlobalColor.black)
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
