"""Per-profile client requirements; estimates never become installation gates."""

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

from launcher.memory import LOW_MEMORY_HOST_MB
from omk.shared.profiles import PlatformRequirements, ServerProfile, SystemRequirements


def _text(text: str, name: str = "", *, muted: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setProperty("muted", muted)
    return label


def _section(title: str) -> tuple[QFrame, QVBoxLayout]:
    panel = QFrame()
    panel.setProperty("panel", True)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(6)
    heading = _text(title)
    heading.setStyleSheet("font-size:17px")
    layout.addWidget(heading)
    return panel, layout


class RequirementsDialog(QDialog):
    """Display the pack's published system requirements and memory guidance."""

    def __init__(self, profile: ServerProfile, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("requirements_" + profile.id)
        self.setWindowTitle("Системные требования · " + profile.name)
        screen = self.screen().availableGeometry()
        self.setFixedWidth(min(680, screen.width() - 30))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)
        title = _text("Системные требования")
        title.setStyleSheet("font-size:24px")
        layout.addWidget(title)
        layout.addWidget(_text(profile.name, muted=True))

        content = self._content(profile)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        close = QPushButton("Понятно")
        close.setObjectName("closeRequirements")
        close.setProperty("primary", True)
        close.clicked.connect(self.accept)
        close.setDefault(True)
        controls = QHBoxLayout()
        controls.addStretch()
        controls.addWidget(close)
        layout.addLayout(controls)

        margins = layout.contentsMargins()
        scrollbar = scroll.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        content_width = self.width() - margins.left() - margins.right() - scrollbar
        content_height = content.layout().totalHeightForWidth(content_width)
        chrome_height = layout.sizeHint().height() - scroll.sizeHint().height()
        available_height = max(1, screen.height() - 30 - chrome_height)
        scroll.setFixedHeight(min(content_height, available_height))

    @classmethod
    def _content(cls, profile: ServerProfile) -> QWidget:
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        requirements = profile.requirements
        if requirements is None:
            body.addWidget(_text("Требования для этой сборки пока не подготовлены."))
            return content
        if profile.status == "planned":
            body.addWidget(_text("СБОРКА ГОТОВИТСЯ", "requirementsState", muted=True))
        body.addWidget(cls._platforms(requirements))
        body.addWidget(cls._hardware(requirements))

        runtime, launch = _section("Запуск и настройки")
        launch.addWidget(_text(requirements.note))
        if profile.loader != "horizon":
            memory = f"Лаунчер выделяет Java до {profile.memory_default_mb / 1024:g} ГБ по умолчанию."
            if profile.memory_recommended_mb < profile.memory_default_mb:
                memory += (
                    f" При {LOW_MEMORY_HOST_MB / 1024:g} ГБ ОЗУ или меньше лаунчер "
                    f"выделяет до {profile.memory_recommended_mb / 1024:g} ГБ."
                )
            launch.addWidget(_text(memory, "requirementsJavaMemory"))
        launch.addWidget(_text(requirements.scope, "requirementsScope", muted=True))
        body.addWidget(runtime)
        body.addStretch()
        return content

    @staticmethod
    def _platforms(requirements: SystemRequirements) -> QFrame:
        panel, layout = _section("Операционные системы")
        platforms = requirements.platforms
        if not isinstance(platforms, PlatformRequirements):
            layout.addWidget(_text(platforms, "requirementsOS"))
            if requirements.macos:
                layout.addWidget(_text(requirements.macos, "requirementsOS_macos"))
            return panel
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        for row, (key, title, support) in enumerate(
            (
                ("windows", "Windows", platforms.windows),
                ("linux", "Linux", platforms.linux),
                ("macos", "macOS", platforms.macos),
            )
        ):
            grid.addWidget(_text(title), row, 0)
            grid.addWidget(
                _text(
                    support or "Профиль пока недоступен",
                    f"requirementsOS_{key}",
                    muted=not support,
                ),
                row,
                1,
            )
        layout.addLayout(grid)
        return panel

    @staticmethod
    def _hardware(requirements: SystemRequirements) -> QFrame:
        panel, layout = _section("Характеристики компьютера")
        if requirements.minimum is None and requirements.recommended is None:
            layout.addWidget(
                _text(
                    requirements.minimum_note or "Параметры уточняются.",
                    "minimumPending",
                    muted=True,
                )
            )
            return panel
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        fields = (
            ("cpu", "Процессор", "cpu"),
            ("ram", "ОЗУ компьютера", "ram_gb"),
            ("graphics", "Графика", "graphics"),
            ("storage", "Место на диске", "storage_gb"),
        )
        for row, (_, caption, _) in enumerate(fields, 1):
            grid.addWidget(_text(caption, muted=True), row, 0)
        for column, (key, title, tier) in enumerate(
            (
                ("minimum", "Минимум", requirements.minimum),
                ("recommended", "Рекомендуется", requirements.recommended),
            ),
            1,
        ):
            grid.addWidget(_text(title), 0, column)
            if tier is None:
                grid.addWidget(_text("Уточняется", muted=True), 1, column)
                continue
            for row, (field, _, attribute) in enumerate(fields, 1):
                value = getattr(tier, attribute)
                text = f"{value} ГБ" if isinstance(value, int) else value
                grid.addWidget(_text(text, f"{key}_{field}"), row, column)
        layout.addLayout(grid)
        if requirements.minimum_note:
            layout.addWidget(
                _text(requirements.minimum_note, "minimumPending", muted=True)
            )
        return panel
