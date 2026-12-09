"""Pack cards and a compact account panel, without session-management clutter."""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from launcher.horizon_profile import HORIZON
from launcher.memory import MemorySnapshot, Preferences
from launcher.pack.player_guides import PACK_GUIDES
from launcher.pumpkin_preview import PUMPKIN
from launcher.skin_view import SkinView
from launcher.ui.player_guide import PlayerGuideDialog
from launcher.ui.requirements_dialog import RequirementsDialog
from launcher.widgets import BusyButton, PackCard
from omk.shared.profiles import ServerProfile, load_profiles


class Dashboard(QWidget):
    """Display pack controls alongside the signed-in account panel."""

    install_requested = Signal(str)
    cancel_requested = Signal()
    message = Signal(str)

    def __init__(
        self,
        preferences: Preferences | None = None,
        machine: MemorySnapshot | None = None,
        *,
        instance_directory: Callable[[str], Path] | None = None,
        preview: ServerProfile | None = None,
        include_pumpkin: bool = False,
        include_horizon: bool = False,
    ) -> None:
        super().__init__()
        self.preferences = preferences or Preferences()
        self._instance_directory = instance_directory
        self._profiles = (preview,) if preview is not None else tuple(load_profiles())
        if include_horizon and preview is None:
            self._profiles += (HORIZON,)
        if include_pumpkin and preview is None:
            self._profiles += (PUMPKIN,)
        machine = machine or MemorySnapshot.read()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 24, 0, 0)
        layout.setSpacing(22)
        content = QWidget()
        packs = QVBoxLayout(content)
        packs.setContentsMargins(0, 0, 8, 0)
        heading = QLabel("Тестовая сборка" if preview is not None else "Наши сборки")
        heading.setStyleSheet("font-size:23px;margin-bottom:6px")
        header = QHBoxLayout()
        header.addWidget(heading)
        header.addStretch()
        self.guide_button = QPushButton("Памятка игрока")
        self.guide_button.setObjectName("openPlayerGuide")
        self.guide_button.setVisible(
            any(profile.id in PACK_GUIDES for profile in self._profiles)
        )
        self.guide_button.clicked.connect(self._show_guide)
        header.addWidget(self.guide_button)
        self.requirements_button = QPushButton("Системные требования")
        self.requirements_button.setObjectName("openSystemRequirements")
        self.requirements_button.setVisible(
            any(profile.requirements is not None for profile in self._profiles)
        )
        self.requirements_button.clicked.connect(self._show_requirements)
        header.addWidget(self.requirements_button)
        packs.addLayout(header)
        self._guide_dialog: PlayerGuideDialog | None = None
        self._requirements_dialog: RequirementsDialog | None = None
        self.cards: dict[str, PackCard] = {}
        for profile in self._profiles:
            card = PackCard(profile, machine, self.preferences.memory.get(profile.id))
            self.cards[profile.id] = card
            card.action.clicked.connect(
                lambda checked=False, pack_id=profile.id: self.install_requested.emit(
                    pack_id
                )
            )
            card.cancel.clicked.connect(self.cancel_requested.emit)
            card.memory.changed.connect(
                lambda value, pack_id=profile.id: self._save_memory(pack_id, value)
            )
            packs.addWidget(card)
        packs.addStretch()
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        layout.addWidget(self._account_panel())

    def _show_guide(self) -> None:
        if self._guide_dialog is None:
            self._guide_dialog = PlayerGuideDialog(
                self, self._profiles, self._instance_directory
            )
        self._guide_dialog.refresh_keys()
        # QDialog.open() turns a macOS popup into a window-modal sheet.
        self._guide_dialog.show()

    def _show_requirements(self) -> None:
        if self._requirements_dialog is None:
            self._requirements_dialog = RequirementsDialog(self._profiles, self)
        dialog = self._requirements_dialog
        if not dialog.isVisible():
            dialog.adjustSize()
            dialog.move(self.window().frameGeometry().center() - dialog.rect().center())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _save_memory(self, pack_id: str, value: int) -> None:
        try:
            self.preferences.save_memory(pack_id, value)
        except OSError, ValueError:
            self.message.emit(
                "Не удалось сохранить настройку памяти. Проверьте доступ к папке лаунчера."
            )

    def _account_panel(self) -> QFrame:
        account = QFrame()
        account.setObjectName("accountPanel")
        account.setProperty("panel", True)
        account.setMinimumWidth(265)
        account.setMaximumWidth(300)
        panel = QVBoxLayout(account)
        panel.setContentsMargins(21, 20, 21, 20)
        self.greeting = QLabel("Ваш профиль")
        self.greeting.setObjectName("greeting")
        self.greeting.setStyleSheet("font-size:21px")
        panel.addWidget(self.greeting)
        caption = QLabel("Ваш персонаж")
        caption.setProperty("muted", True)
        panel.addWidget(caption)
        self.skin_preview = SkinView()
        panel.addWidget(self.skin_preview, 1)
        self.upload_button = BusyButton("Загрузить скин…")
        self.upload_button.setObjectName("uploadSkin")
        panel.addWidget(self.upload_button)
        self.reset_skin_button = BusyButton("Сбросить скин")
        self.reset_skin_button.setProperty("quiet", True)
        self.reset_skin_button.setObjectName("resetSkin")
        panel.addWidget(self.reset_skin_button)
        self.change_password = BusyButton("Сменить пароль")
        self.change_password.setProperty("quiet", True)
        self.change_password.setObjectName("changePassword")
        panel.addWidget(self.change_password)
        return account
