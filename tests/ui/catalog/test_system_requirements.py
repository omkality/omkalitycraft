from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea

from launcher.horizon_profile import HORIZON
from launcher.memory import MemorySnapshot
from launcher.pumpkin_preview import PUMPKIN
from launcher.ui.requirements_dialog import RequirementsDialog
from launcher.widgets import PackCard
from omk.shared.profiles import load_profiles
from tests.fixtures.ui.catalog.system_requirements import card

__all__ = ["card"]


def test_open_repeatedly_and_close_by_keyboard_without_touching_installation(
    qtbot, card
):
    calls = []
    card.action.clicked.connect(lambda: calls.append("install"))
    selected = card.memory.selected_mb
    qtbot.mouseClick(card.requirements_button, Qt.MouseButton.LeftButton)
    dialog = card._requirements_dialog
    assert dialog.isVisible() and dialog.parentWidget() is card
    assert dialog.findChild(QLabel, "recommended_ram").text() == "16 ГБ"
    assert "6 ГБ" in dialog.findChild(QLabel, "requirementsJavaMemory").text()
    assert dialog.findChild(QLabel, "minimum_ram").text() == "8 ГБ"
    card._show_requirements()
    assert card._requirements_dialog is dialog
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    qtbot.mouseClick(card.requirements_button, Qt.MouseButton.LeftButton)
    assert card._requirements_dialog is dialog and dialog.isVisible()
    qtbot.mouseClick(
        dialog.findChild(QPushButton, "closeRequirements"),
        Qt.MouseButton.LeftButton,
    )
    assert not dialog.isVisible()
    assert calls == [] and card.memory.selected_mb == selected


def test_requirements_fit_without_scroll_and_keep_platforms_plain(qtbot, card):
    requirements = replace(
        card.profile.requirements,
        platforms=replace(
            card.profile.requirements.platforms,
            windows="<a href='https://example.invalid'>Windows</a>",
        ),
    )
    dialog = RequirementsDialog(replace(card.profile, requirements=requirements), card)
    qtbot.addWidget(dialog)
    dialog.show()
    text = dialog.findChild(QLabel, "requirementsOS_windows")
    assert text.textFormat() == Qt.TextFormat.PlainText
    assert dialog.height() <= dialog.screen().availableGeometry().height()
    assert dialog.findChild(QScrollArea).verticalScrollBar().maximum() == 0
    assert dialog.windowType() == Qt.WindowType.Popup
    assert dialog.findChild(QLabel, "minimum_storage").text() == "10 ГБ"


def test_pumpkin_card_shows_hardware_and_java_memory_separately(qtbot):
    card = PackCard(PUMPKIN, MemorySnapshot(8192, 6000))
    qtbot.addWidget(card)
    card.show()
    qtbot.mouseClick(card.requirements_button, Qt.MouseButton.LeftButton)

    dialog = card._requirements_dialog
    assert dialog.isVisible()
    assert dialog.findChild(QLabel, "minimum_ram").text() == "8 ГБ"
    assert dialog.findChild(QLabel, "recommended_ram").text() == "16 ГБ"
    assert "12 ГБ ОЗУ" in dialog.findChild(QLabel, "requirementsScope").text()
    assert "4 ГБ" in dialog.findChild(QLabel, "requirementsJavaMemory").text()
    assert "Vulkan 1.3" in dialog.findChild(QLabel, "minimum_graphics").text()
    assert "10 и 11" in dialog.findChild(QLabel, "requirementsOS_windows").text()


@pytest.mark.parametrize(
    "pack_id, linux, macos",
    [
        ("dj2", "Ubuntu 24.04", "требуется Rosetta 2"),
        ("cte2", "x64", "Apple Silicon"),
        ("horizon", "Профиль пока недоступен", "Профиль пока недоступен"),
        ("pumpkin", "Профиль пока недоступен", "Профиль пока недоступен"),
    ],
    ids=("dj2", "cte2", "horizon", "pumpkin"),
)
def test_each_pack_displays_windows_linux_and_macos_in_order(
    qtbot, card, pack_id, linux, macos
):
    profile = next(p for p in (*load_profiles(), HORIZON, PUMPKIN) if p.id == pack_id)
    dialog = RequirementsDialog(profile, card)
    qtbot.addWidget(dialog)
    dialog.show()
    windows_label = dialog.findChild(QLabel, "requirementsOS_windows")
    linux_label = dialog.findChild(QLabel, "requirementsOS_linux")
    macos_label = dialog.findChild(QLabel, "requirementsOS_macos")
    assert windows_label.y() < linux_label.y() < macos_label.y()
    assert "x64" in windows_label.text()
    assert linux in linux_label.text()
    assert macos in macos_label.text()
    if profile.id == "horizon":
        assert (
            "Vulkan или DirectX 12" in dialog.findChild(QLabel, "minimumPending").text()
        )
        assert not dialog.findChild(QLabel, "requirementsJavaMemory")
    else:
        assert dialog.findChild(QLabel, "minimum_cpu")
        assert dialog.findChild(QLabel, "recommended_cpu")


def test_pending_pack_and_missing_requirements_do_not_advertise_readiness(
    qtbot, card, planned_profile
):
    planned = PackCard(planned_profile, MemorySnapshot(16384, 12000))
    qtbot.addWidget(planned)
    planned.show()
    qtbot.mouseClick(planned.requirements_button, Qt.MouseButton.LeftButton)
    assert not planned.action.isEnabled() and not planned.memory.slider.isEnabled()
    assert (
        planned._requirements_dialog.findChild(QLabel, "requirementsState").text()
        == "СБОРКА ГОТОВИТСЯ"
    )
    assert planned._requirements_dialog.findChild(QLabel, "recommended_ram") is None
    dialog = RequirementsDialog(replace(card.profile, requirements=None), card)
    qtbot.addWidget(dialog)
    assert "Требования для этой сборки пока не подготовлены." in [
        label.text() for label in dialog.findChildren(QLabel)
    ]
