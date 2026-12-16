"""Show the current startup stage and progress of a verified launcher download."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from launcher.download_progress import format_download_speed
from launcher.install import Progress
from launcher.ui.theme import STYLE


class StartupWindow(QWidget):
    """Display updater messages on the GUI thread while the worker runs."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("OmkalityCraft")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.setMinimumSize(536, 128)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(14)
        header = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet("font-size:18px")
        self.percent = QLabel()
        self.percent.setStyleSheet("font-size:18px")
        header.addWidget(self.title, 1)
        header.addWidget(self.percent)
        layout.addLayout(header)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName("Скачивание обновления лаунчера")
        layout.addWidget(self.bar)
        details = QHBoxLayout()
        details.setSpacing(16)
        self.amount = QLabel()
        self.remaining = QLabel()
        self.remaining.setProperty("muted", True)
        self.speed = QLabel()
        details.addWidget(self.amount)
        details.addWidget(self.remaining)
        details.addStretch()
        details.addWidget(self.speed)
        layout.addLayout(details)
        self.set_status(Progress("Проверяем обновления лаунчера…", 0, 0))

    def set_status(self, progress: Progress) -> None:
        """Hide download details when checking, extracting or starting the app."""
        self.title.setText(progress.stage)
        for widget in (self.percent, self.bar, self.amount, self.remaining, self.speed):
            widget.setVisible(progress.total > 0)
        if not progress.total:
            return
        self.percent.setText(f"{progress.percent}%")
        self.bar.setValue(progress.percent)
        unit, name = (1024**2, "МБ") if progress.total >= 1024**2 else (1024, "КБ")
        self.amount.setText(
            f"{progress.done / unit:.1f} из {progress.total / unit:.1f} {name}"
        )
        left = (progress.total - progress.done) / unit
        value = "< 0.1" if 0 < left < 0.05 else f"{left:.1f}"
        self.remaining.setText(f"Осталось {value} {name}")
        self.speed.setText(format_download_speed(progress.bytes_per_second))
