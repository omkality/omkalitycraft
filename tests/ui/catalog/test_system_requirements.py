from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QScrollArea, QWidget

from launcher.dashboard import Dashboard
from launcher.memory import MemorySnapshot
from launcher.ui.requirements_dialog import RequirementsDialog
from omk.shared.profiles import load_profiles


def test_catalogue_reuses_one_requirements_window_without_touching_installation(qtbot):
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

    qtbot.mouseClick(window.requirements_button, Qt.MouseButton.LeftButton)
    dialog = window.findChild(RequirementsDialog, "systemRequirements")
    assert dialog.isVisible() and dialog.windowType() == Qt.WindowType.Popup
    assert [button.text() for button in window.findChildren(QPushButton)].count(
        "Системные требования"
    ) == 1
    sections = {
        pack: dialog.findChild(QFrame, "requirements_" + pack)
        for pack in ("dj2", "cte2", "horizon", "pumpkin")
    }
    for panel in sections.values():
        labels = {label.text() for label in panel.findChildren(QLabel)}
        assert {"Процессор", "ОЗУ", "Графика", "Диск"} <= labels
        assert all("Java" not in label for label in labels)
    assert "Rosetta 2" in sections["dj2"].findChild(QLabel, "requirementsOS").text()
    assert "Apple M1" in sections["cte2"].findChild(QLabel, "requirementsOS").text()
    assert "Rosetta" not in sections["cte2"].findChild(QLabel, "requirementsOS").text()
    assert "Linux x64" in sections["horizon"].findChild(QLabel, "requirementsOS").text()
    assert "macOS" not in sections["horizon"].findChild(QLabel, "requirementsOS").text()
    assert "macOS 12" in sections["pumpkin"].findChild(QLabel, "requirementsOS").text()
    assert "Ориентир" in {
        label.text() for label in sections["horizon"].findChildren(QLabel)
    }
    assert "8 ГБ / 12 ГБ со встроенной графикой" in {
        label.text() for label in sections["pumpkin"].findChildren(QLabel)
    }

    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    qtbot.mouseClick(window.requirements_button, Qt.MouseButton.LeftButton)
    assert window.findChildren(RequirementsDialog) == [dialog] and dialog.isVisible()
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
    dialog = RequirementsDialog((replace(profile, requirements=requirements),), parent)
    qtbot.addWidget(dialog)
    dialog.show()
    text = dialog.findChild(QLabel, "requirementsOS")
    assert text.textFormat() == Qt.TextFormat.PlainText
    assert text.text().startswith("<b>")
    assert dialog.height() <= dialog.screen().availableGeometry().height()
    assert dialog.findChild(QScrollArea).verticalScrollBar().maximum() == 0
