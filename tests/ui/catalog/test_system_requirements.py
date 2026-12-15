from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QScrollArea, QWidget

from launcher.dashboard import Dashboard
from launcher.memory import MemorySnapshot
from launcher.ui.requirements_dialog import RequirementsDialog
from omk.shared.profiles import load_profiles


def test_each_card_opens_its_requirements_without_touching_installation(qtbot):
    window = Dashboard(
        machine=MemorySnapshot(16384, 12000), include_horizon=True, include_pumpkin=True
    )
    qtbot.addWidget(window)
    window.resize(1060, 675)
    window.show()
    calls = []
    window.install_requested.connect(calls.append)
    card = window.cards["dj2"]
    memory = card.memory.selected_mb
    buttons = window.findChildren(QPushButton, "openSystemRequirements")
    assert {button.parentWidget() for button in buttons} == set(window.cards.values())
    scroll = window.findChild(QScrollArea)
    dialogs = {}
    platforms = {}
    labels = {}
    for pack, pack_card in window.cards.items():
        button = pack_card.findChild(QPushButton, "openSystemRequirements")
        scroll.ensureWidgetVisible(button)
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        dialog = pack_card.findChild(RequirementsDialog, "systemRequirements")
        assert dialog.isVisible() and dialog.windowType() == Qt.WindowType.Popup
        panel = dialog.findChild(QFrame, "requirements_" + pack)
        assert len(dialog.findChildren(QLabel, "requirementsOS")) == 1
        platforms[pack] = panel.findChild(QLabel, "requirementsOS").text()
        specification_labels = panel.findChildren(QLabel)
        assert len(specification_labels) == 10
        labels[pack] = {label.text() for label in specification_labels}
        assert not {"Минимум", "Рекомендуется", "Ориентир"} & labels[pack]
        assert {"Процессор", "ОЗУ", "Графика", "Диск"} <= labels[pack]
        assert all("Java" not in label for label in labels[pack])
        dialogs[pack] = dialog
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        assert not dialog.isVisible()

    assert "Rosetta 2" in platforms["dj2"]
    assert "Apple M1" in platforms["cte2"] and "Rosetta" not in platforms["cte2"]
    assert "Linux x64" in platforms["horizon"]
    assert "macOS Apple Silicon" in platforms["horizon"]
    assert "macOS 12" in platforms["pumpkin"]
    assert "Core i7-7500U / Apple Silicon" in labels["horizon"]
    assert "Vulkan, DirectX 12 или Metal" in labels["horizon"]
    assert "8 ГБ / 12 ГБ со встроенной графикой" in labels["pumpkin"]

    button = card.findChild(QPushButton, "openSystemRequirements")
    scroll.ensureWidgetVisible(button)
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    dialog = dialogs["dj2"]
    assert card.findChildren(RequirementsDialog) == [dialog] and dialog.isVisible()
    qtbot.mouseClick(
        dialog.findChild(QPushButton, "closeRequirements"), Qt.MouseButton.LeftButton
    )
    assert not dialog.isVisible()
    assert calls == [] and card.memory.selected_mb == memory


def test_requirements_dialog_fits_screen_and_shows_platform_text_literally(qtbot):
    profile = load_profiles()[0]
    requirements = replace(
        profile.requirements, platforms="<b>Операционная система</b>"
    )
    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = RequirementsDialog(replace(profile, requirements=requirements), parent)
    qtbot.addWidget(dialog)
    dialog.show()
    text = dialog.findChild(QLabel, "requirementsOS")
    assert text.textFormat() == Qt.TextFormat.PlainText
    assert text.text().startswith("<b>")
    assert dialog.height() <= dialog.screen().availableGeometry().height()
    assert dialog.findChild(QScrollArea).verticalScrollBar().maximum() == 0
