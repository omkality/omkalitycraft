"""Explain launcher network activity and allow optional reports in supported builds."""

from PySide6.QtCore import Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from launcher.memory import Preferences
from launcher.ui.theme import ASSETS, ICE
from launcher.widgets import open_link


class PrivacyDialog(QDialog):
    """Show the bundled privacy policy and persist a choice before enabling delivery."""

    changed = Signal(bool)

    def __init__(
        self, parent: QWidget, preferences: Preferences, *, available: bool
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Конфиденциальность")
        self.setObjectName("privacyDialog")
        self.setMinimumSize(520, 360)
        self.resize(660, min(560, parent.screen().availableGeometry().height() - 90))
        self.preferences = preferences
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        policy = QTextBrowser()
        policy.setObjectName("privacyPolicy")
        policy.setOpenLinks(False)
        policy.anchorClicked.connect(lambda url: open_link(url.toString()))
        family = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family()
        policy.setStyleSheet(
            "QTextBrowser {border: none; padding-right: 12px; font-weight: 400;"
            f"font-family: '{family}'; color: {ICE};}}"
        )
        policy.setMarkdown((ASSETS / "PRIVACY.md").read_text(encoding="utf-8"))
        layout.addWidget(policy, 1)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("error", True)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        self.reports = QCheckBox("Отправлять краткие отчёты о сбоях")
        self.reports.setObjectName("sendCrashReports")
        self.reports.setEnabled(available)
        self.reports.setChecked(available and preferences.send_reports)
        if not available:
            self.reports.setText("В этом выпуске отправка отключена")
        self.reports.clicked.connect(self._save)
        buttons.addWidget(self.reports)
        buttons.addStretch()
        close = QPushButton("Готово")
        close.setProperty("primary", True)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def _save(self, enabled: bool) -> None:
        try:
            self.preferences.save_reports(enabled)
        except OSError, ValueError:
            self.reports.setChecked(self.preferences.send_reports)
            self.error.setText(
                "Не удалось сохранить выбор. Проверьте доступ к папке лаунчера."
            )
            self.error.show()
            return
        self.error.hide()
        self.changed.emit(enabled)
