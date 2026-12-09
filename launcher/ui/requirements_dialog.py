"""Display hardware and platform requirements for the launcher catalogue."""

from collections.abc import Iterable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from omk.shared.profiles import HardwareTier, PlatformRequirements, ServerProfile

_SHORT_NAMES = {"horizon": "Horizon", "pumpkin": "Pumpkin"}


def _text(text: str, *, muted: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setProperty("muted", muted)
    return label


def _ram(tier: HardwareTier) -> str:
    if tier.integrated_ram_gb is not None:
        return f"{tier.ram_gb} ГБ / {tier.integrated_ram_gb} ГБ со встроенной графикой"
    return f"{tier.ram_gb} ГБ"


class RequirementsDialog(QDialog):
    """Show comparable machine specifications in one scrollable dialog."""

    def __init__(self, profiles: Iterable[ServerProfile], parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("systemRequirements")
        self.setWindowTitle("Системные требования")
        screen = parent.window().screen().availableGeometry()
        self.setFixedWidth(min(860, screen.width() - 30))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        title = _text(self.windowTitle())
        title.setStyleSheet("font-size:24px")
        layout.addWidget(title)

        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 8, 0)
        body.setSpacing(9)
        for profile in profiles:
            if profile.requirements is not None:
                body.addWidget(self._profile(profile))

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        controls = QHBoxLayout()
        controls.addStretch()
        close = QPushButton("Закрыть")
        close.setObjectName("closeRequirements")
        close.setProperty("primary", True)
        close.clicked.connect(self.accept)
        controls.addWidget(close)
        layout.addLayout(controls)

        margins = layout.contentsMargins()
        scrollbar = scroll.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        content_width = self.width() - margins.left() - margins.right() - scrollbar
        content_height = body.totalHeightForWidth(content_width)
        chrome_height = layout.sizeHint().height() - scroll.sizeHint().height()
        scroll.setFixedHeight(
            min(content_height, max(1, screen.height() - 50 - chrome_height))
        )

    @staticmethod
    def _profile(profile: ServerProfile) -> QFrame:
        requirements = profile.requirements
        assert requirements is not None
        panel = QFrame()
        panel.setObjectName("requirements_" + profile.id)
        panel.setProperty("panel", True)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(13, 9, 13, 10)
        layout.setSpacing(6)
        heading = _text(_SHORT_NAMES.get(profile.id, profile.name))
        heading.setWordWrap(False)
        heading.setStyleSheet("font-size:17px")
        layout.addWidget(heading)

        platforms = requirements.platforms
        if isinstance(platforms, PlatformRequirements):
            platforms = " · ".join(
                f"{system} {variant}"
                for system, variant in (
                    ("Windows", platforms.windows),
                    ("Linux", platforms.linux),
                    ("macOS", platforms.macos),
                )
                if variant
            )
        elif requirements.macos:
            platforms += " · " + requirements.macos
        os_label = _text(platforms, muted=True)
        os_label.setObjectName("requirementsOS")
        layout.addWidget(os_label)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 2)
        grid.setColumnStretch(3, 3)
        for column, heading_text in enumerate(
            ("", "Процессор", "ОЗУ", "Графика", "Диск")
        ):
            if heading_text:
                grid.addWidget(_text(heading_text, muted=True), 0, column)
        for row, (caption, tier) in enumerate(
            (
                ("Минимум", requirements.minimum),
                (
                    "Ориентир" if requirements.minimum is None else "Рекомендуется",
                    requirements.recommended,
                ),
            ),
            1,
        ):
            if tier is not None:
                for column, value in enumerate(
                    (
                        caption,
                        tier.cpu,
                        _ram(tier),
                        tier.graphics,
                        f"{tier.storage_gb} ГБ",
                    )
                ):
                    grid.addWidget(
                        _text(value, muted=column == 0),
                        row,
                        column,
                        Qt.AlignmentFlag.AlignTop,
                    )
        if requirements.minimum is not None or requirements.recommended is not None:
            layout.addLayout(grid)
        return panel
