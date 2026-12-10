"""Small native Qt controls for real states and restrained animation."""

import html
from dataclasses import dataclass
from typing import override
from urllib.parse import urlsplit

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from launcher.download_progress import format_download_speed
from launcher.install import Progress
from launcher.memory import MemorySnapshot
from launcher.ui.memory_widget import MemoryControl
from launcher.ui.requirements_dialog import RequirementsDialog
from launcher.ui.theme import ASSETS, BORDER, ICE, MUTED, SUCCESS, SURFACE, WARNING
from omk.shared.profiles import ServerProfile

PACK_CARD_PADDING = 12


@dataclass(frozen=True)
class _PackStatus:
    label: str
    action: str
    color: str = MUTED
    wrap: bool = False


_CHECKING_INSTALLATION = _PackStatus("", "Проверяем сборку…")
_NOT_INSTALLED = _PackStatus("Не установлена", "Скачать сборку")


def open_link(url: str) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme == "https"
        and parsed.hostname
        and not parsed.username
        and not parsed.password
    ):
        QDesktopServices.openUrl(QUrl(url))


def external_label(text: str, url: str, *, icon_name: str | None = None) -> QLabel:
    icon = QUrl.fromLocalFile(str(ASSETS / "external-link.svg")).toString()
    prefix = ""
    if icon_name is not None:
        channel = QUrl.fromLocalFile(str(ASSETS / icon_name)).toString()
        prefix = f'<img src="{html.escape(channel, quote=True)}" width="16" height="16">&nbsp;&nbsp;'
    widget = QLabel(
        f'<a href="{html.escape(url, quote=True)}" style="color:{ICE};text-decoration:none">'
        f'{prefix}{html.escape(text)}&nbsp;<img src="{html.escape(icon, quote=True)}" width="11" height="11"></a>'
    )
    widget.setTextInteractionFlags(
        Qt.TextInteractionFlag.LinksAccessibleByMouse
        | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
    )
    widget.linkActivated.connect(open_link)
    widget.setWordWrap(False)
    return widget


class BusyButton(QPushButton):
    """Show that a Qt button's asynchronous operation is in progress."""

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(text, parent)
        self._busy = False
        self._angle = 0
        self._normal_text = text
        self.timer = QTimer(self)
        self.timer.setInterval(35)
        self.timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self._angle = (self._angle + 18) % 360
        self.update()

    def set_busy(self, busy: bool, message: str = "") -> None:
        """Update the busy flag and associated button animation."""
        if busy and not self._busy:
            self._normal_text = self.text()
        self._busy = busy
        self.setEnabled(not busy)
        self.setText(message or self._normal_text)
        self.timer.start() if busy else self.timer.stop()
        self.update()

    @override
    def paintEvent(self, event) -> None:
        """Draw the button and its progress indicator when busy."""
        super().paintEvent(event)
        if self._busy:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(ICE), 2.2))
            painter.drawArc(
                17, self.height() // 2 - 6, 12, 12, self._angle * 16, 250 * 16
            )


def artwork(name: str, width: int, height: int) -> QPixmap:
    """Draw a profile cover in a rounded frame at the card size."""
    path = ASSETS / name
    pixmap = QPixmap(width, height)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    bounds = QRectF(0.5, 0.5, width - 1, height - 1)
    frame = QPainterPath()
    frame.addRoundedRect(bounds, 6, 6)
    painter.fillPath(frame, QColor(SURFACE))
    painter.setClipPath(frame)
    if path.suffix == ".png":
        cover = QPixmap(str(path)).scaled(
            width,
            height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter.drawPixmap(
            (width - cover.width()) // 2, (height - cover.height()) // 2, cover
        )
    else:
        QSvgRenderer(str(path)).render(painter, bounds)
    painter.setClipping(False)
    painter.setPen(QPen(QColor(BORDER), 1))
    painter.drawPath(frame)
    painter.end()
    return pixmap


class PackCard(QFrame):
    """Show release metadata, status and controls for a single pack."""

    def __init__(
        self,
        profile: ServerProfile,
        machine: MemorySnapshot | None = None,
        requested_mb: int | None = None,
    ) -> None:
        super().__init__()
        self.profile = profile
        self.server_block_reason: str | None = None
        self._local_status = (
            _PackStatus("Планируется", "Скоро")
            if profile.status == "planned"
            else _CHECKING_INSTALLATION
        )
        self.setProperty("panel", True)
        self.setObjectName("pack_" + profile.id)
        layout = QVBoxLayout(self)
        padding = PACK_CARD_PADDING
        layout.setContentsMargins(padding, padding, padding, padding)
        layout.setSpacing(4)
        layout.addLayout(self._header(profile))
        layout.addSpacing(padding - layout.spacing())
        description = QLabel(profile.description)
        description.setObjectName("description_" + profile.id)
        description.setWordWrap(True)
        description.setProperty("muted", True)
        layout.addWidget(description)
        credits = QHBoxLayout()
        credit_label = {
            "forge": "Авторы сборки",
            "horizon": "Авторы Horizon",
        }.get(profile.loader, "Авторы сервера")
        credits.addWidget(external_label(credit_label, profile.project_url))
        translation = (
            external_label(profile.translation_label, profile.translation_url)
            if profile.translation_url
            else QLabel(profile.translation_label)
        )
        translation.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        credits.addWidget(translation, 1)
        layout.addLayout(credits)
        self._requirements_dialog: RequirementsDialog | None = None
        if profile.requirements is not None:
            layout.addWidget(
                self._requirements_button(), 0, Qt.AlignmentFlag.AlignRight
            )
        self.memory = MemoryControl(
            profile, machine or MemorySnapshot.read(), requested_mb
        )
        layout.addWidget(self.memory)
        self.memory.setVisible(profile.loader != "horizon")
        layout.addLayout(self._status_row(profile))
        self.progress = QProgressBar()
        self.progress.setObjectName("progress_" + profile.id)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        layout.addSpacing(padding - layout.spacing())
        row = QHBoxLayout()
        self.action = BusyButton(self._local_status.action)
        self.action.setObjectName("install_" + profile.id)
        self.action.setProperty("primary", True)
        self.action.setEnabled(False)
        row.addWidget(self.action, 1)
        self.cancel = QPushButton("Приостановить")
        self.cancel.setObjectName("cancel_" + profile.id)
        self.cancel.hide()
        row.addWidget(self.cancel)
        layout.addLayout(row)
        self.installed = False

    def _requirements_button(self) -> QPushButton:
        button = QPushButton("Системные требования")
        button.setObjectName("openSystemRequirements")
        button.setProperty("quiet", True)
        button.clicked.connect(self._show_requirements)
        return button

    def _show_requirements(self) -> None:
        if self._requirements_dialog is None:
            self._requirements_dialog = RequirementsDialog(self.profile, self)
        dialog = self._requirements_dialog
        if not dialog.isVisible():
            dialog.adjustSize()
            dialog.move(self.window().frameGeometry().center() - dialog.rect().center())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _status_row(self, profile: ServerProfile) -> QHBoxLayout:
        self.state_label = QLabel(self._local_status.label)
        self.state_label.setObjectName("state_" + profile.id)
        self.state_label.setStyleSheet(f"color:{MUTED};background:transparent")
        state_row = QHBoxLayout()
        state_row.addWidget(self.state_label)
        self.online_label = QLabel("Сервер готовится")
        self.online_label.setObjectName("online_" + profile.id)
        self.online_label.setProperty("muted", True)
        self.online_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.online_label.setVisible(profile.status != "planned")
        state_row.addWidget(self.online_label, 1)
        return state_row

    def set_server_status(self, value):
        """Display the current server state and player counts."""
        if value is None:
            text = "Онлайн недоступен"
        elif not isinstance(value, dict):
            text = "Сервер готовится"
        elif value.get("state") in ("stopped", "offline"):
            text = (
                "Сервер выключен"
                if value["state"] == "stopped"
                else "Сервер недоступен"
            )
            self.server_block_reason = text
        elif value.get("state") == "checking":
            text = "Проверяем онлайн…"
        elif (
            value.get("state") == "online"
            and all(
                type(value.get(key)) is int and 0 <= value[key] <= 100000
                for key in ("online", "max")
            )
            and value["max"] > 0
        ):
            text = f"Онлайн: {value['online']} / {value['max']}"
            self.server_block_reason = None
        else:
            text = "Онлайн недоступен"
        self.online_label.setText(text)

    def refresh_controls(self, *, idle: bool, has_installer: bool) -> None:
        """Apply server availability without interrupting an active game or download."""
        enabled = (
            idle
            and self.profile.status != "planned"
            and self.server_block_reason is None
        )
        self.action.setEnabled(
            enabled
            and has_installer
            and self._local_status is not _CHECKING_INSTALLATION
        )
        self.memory.setEnabled(enabled)
        if idle:
            self._show_local_status()

    def _show_local_status(self) -> None:
        status = self._local_status
        if self.server_block_reason is not None and self.profile.status != "planned":
            status = _NOT_INSTALLED
        self.state_label.setWordWrap(status.wrap)
        self.state_label.setStyleSheet(f"color:{status.color};background:transparent")
        self.state_label.setText(status.label)
        self.action.setText(status.action)

    def _header(self, profile: ServerProfile) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(PACK_CARD_PADDING)
        cover = QLabel()
        cover.setPixmap(artwork(profile.artwork, 144, 77))
        cover.setFixedSize(144, 77)
        cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(cover)
        heading = QVBoxLayout()
        heading.setSpacing(4)
        name = QLabel(profile.name)
        name.setStyleSheet("font-size:19px;background:transparent")
        heading.addWidget(name)
        version = (
            profile.pack_version
            if profile.pack_version != "unselected"
            else "Сборка ещё не подготовлена"
        )
        self.version_link = external_label(version, profile.version_url)
        heading.addWidget(self.version_link)
        version_detail = f"Minecraft Java {profile.minecraft}"
        if profile.loader == "horizon":
            version_detail = f"Minecraft {profile.minecraft}  ·  Нативный клиент"
        if profile.loader == "forge":
            version_detail = f"Minecraft {profile.minecraft}  ·  Forge"
            if profile.forge_version:
                version_detail += " " + profile.forge_version
        detail = QLabel(version_detail)
        detail.setProperty("muted", True)
        heading.addWidget(detail)
        header.addLayout(heading, 1)
        return header

    def set_local_state(self, state: dict) -> None:
        """Update installation controls from the verified local pack state."""
        local = state.get("state")
        self.installed = local == "installed" or (
            local == "incomplete" and state.get("install_complete") is True
        )
        if local == "installed":
            self._local_status = _PackStatus(
                "Установлена · " + state["version"], "Играть", SUCCESS
            )
        elif self.installed:
            self._local_status = _PackStatus(
                "Файлы изменились · нужна проверка", "Проверить и играть"
            )
        elif local == "incomplete":
            self._local_status = _PackStatus(
                "Загрузка не завершена", "Продолжить загрузку"
            )
        else:
            self._local_status = _NOT_INSTALLED
        self._show_local_status()

    def update_progress(self, progress: Progress) -> None:
        """Show the current stage, completion percentage and download rate."""
        self.state_label.setWordWrap(False)
        self.state_label.setStyleSheet(f"color:{MUTED};background:transparent")
        self.progress.show()
        self.cancel.show()
        self.action.set_busy(True, "Подождите…")
        self.progress.setRange(0, 100 if progress.total else 0)
        if progress.total:
            self.progress.setValue(progress.percent)
        if progress.stage.startswith("Скач"):
            text = (
                f"Скачивание · {progress.percent}% · "
                f"{progress.done / 1024**2:.0f} / {progress.total / 1024**2:.0f} МБ"
            )
            if speed := format_download_speed(progress.bytes_per_second):
                text += f" · {speed}"
            self.state_label.setText(text)
        else:
            self.state_label.setText(progress.stage)

    def finished(
        self, *, success: bool, message: str = "", version: str | None = None
    ) -> None:
        """Restore the card's controls after an installation attempt."""
        self.action.set_busy(False)
        self.progress.hide()
        self.cancel.hide()
        if success:
            self.installed = True
            self._local_status = _PackStatus(
                "Установлена · " + (version or "готова к игре"), "Играть", SUCCESS
            )
        else:
            self._local_status = _PackStatus(
                message or "Загрузка не завершена",
                "Повторить" if self.installed else "Продолжить загрузку",
                WARNING,
                wrap=True,
            )
        self._show_local_status()
