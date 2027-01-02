from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QLabel, QPushButton, QStackedWidget, QToolButton, QWidget

from launcher.dashboard import Dashboard
from launcher.horizon_profile import HORIZON
from launcher.memory import MemorySnapshot
from launcher.pumpkin_preview import PUMPKIN
from launcher.ui.player_guide import PlayerGuideDialog
from omk.shared.profiles import load_profiles


def _open_guide(qtbot, tmp_path):
    window = Dashboard(
        machine=MemorySnapshot(16384, 12000),
        instance_directory=lambda pack_id: tmp_path / pack_id,
    )
    qtbot.addWidget(window)
    window.resize(1060, 675)
    window.show()
    qtbot.mouseClick(window.guide_button, Qt.MouseButton.LeftButton)
    return window, window.findChild(PlayerGuideDialog, "playerGuide")


def _select(qtbot, dialog, name):
    qtbot.mouseClick(dialog.findChild(QPushButton, name), Qt.MouseButton.LeftButton)
    page = dialog.pages.currentWidget()
    assert page.objectName() == name + "Page"
    return page


def test_horizon_preview_has_a_claim_guide_and_copyable_commands(qtbot):
    window = Dashboard(machine=MemorySnapshot(4096, 3000), preview=HORIZON)
    qtbot.addWidget(window)
    window.resize(1060, 675)
    window.show()
    qtbot.mouseClick(window.guide_button, Qt.MouseButton.LeftButton)
    dialog = window.findChild(PlayerGuideDialog, "playerGuide")
    page = _select(qtbot, dialog, "guideClaims_rust")
    labels = {label.text(): label for label in page.findChildren(QLabel)}
    for command in ("/claim", "/claiminfo", "/unclaim", "/trust Alex", "/untrust Alex"):
        assert (
            labels[command].textInteractionFlags()
            & Qt.TextInteractionFlag.TextSelectableByMouse
        )
    assert any("16 × 16" in caption for caption in labels)


def test_commands_live_in_the_command_section_and_rules_have_no_commands(
    qtbot, tmp_path
):
    window, dialog = _open_guide(qtbot, tmp_path)
    assert dialog.isVisible() and dialog.pages.count() == 6
    for name in (
        "guideRules",
        "guideClaims_dj2",
        "guideWorlds_dj2",
        "guideClaims_cte2",
    ):
        page = _select(qtbot, dialog, name)
        labels = [label.text() for label in page.findChildren(QLabel)]
        assert labels and not any(text.startswith("/") for text in labels)
        if name == "guideClaims_dj2":
            for object_name in ("claimsButtonScreenshot", "claimsMapScreenshot"):
                assert not page.findChild(QLabel, object_name).pixmap().isNull()
        if name == "guideRules":
            assert any("X-ray" in text for text in labels)
            assert any("Краш-машины" in text for text in labels)
        if name == "guideWorlds_dj2":
            assert "Вещи после смерти" in labels
            assert any(
                "своей могиле" in text and "приседания" in text for text in labels
            )

    page = _select(qtbot, dialog, "guideCommands")
    scopes = page.findChild(QStackedWidget, "guideCommandScopes")
    assert scopes.count() == 3
    common = [label.text() for label in scopes.widget(0).findChildren(QLabel)]
    assert "/help" in common and "/rtp" not in common
    dj2 = [label.text() for label in scopes.widget(1).findChildren(QLabel)]
    assert {
        "/sethome",
        "/sethome base",
        "/home",
        "/home base",
        "/delhome",
        "/delhome base",
        "/rtp",
        "/tpaccept Alex",
    }.issubset(dj2)
    assert {"/resource", "/chunks claim", "/bq_user refresh"}.issubset(dj2)
    cte2 = [label.text() for label in scopes.widget(2).findChildren(QLabel)]
    assert {"/flan menu", "/flan list"}.issubset(cte2)
    assert "/rtp" not in cte2 and "/chunks claim" not in cte2
    assert all(text.isascii() for text in common + dj2 if text.startswith("/"))
    for tab, pack, tools in (
        (1, "dj2", ("BetterQuesting", "«Пригласить»")),
        (2, "cte2", ("FTB Teams", "зелёный плюс")),
    ):
        for index, tool in enumerate(tools):
            screenshot = scopes.widget(tab).findChild(
                QLabel, f"questTeamScreenshot_{pack}_{index}"
            )
            assert not screenshot.pixmap().isNull()
            assert tool in screenshot.accessibleName()
    assert any("Присоединиться" in text for text in dj2)
    assert any("поле Username" in text for text in dj2)
    assert any("По умолчанию Ё / `" in text for text in dj2)
    assert "Create a Party" in cte2
    assert any("галочку в приглашении" in text for text in cte2)

    memory = window.cards["dj2"].memory.selected_mb
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    assert window.cards["dj2"].memory.selected_mb == memory
    qtbot.mouseClick(window.guide_button, Qt.MouseButton.LeftButton)
    assert window.findChildren(PlayerGuideDialog) == [dialog] and dialog.isVisible()
    qtbot.mouseClick(
        dialog.findChild(QPushButton, "closePlayerGuide"), Qt.MouseButton.LeftButton
    )
    assert not dialog.isVisible()


def test_clicking_outside_the_guide_dismisses_the_popup(qtbot, tmp_path):
    window, dialog = _open_guide(qtbot, tmp_path)
    assert dialog.windowType() == Qt.WindowType.Popup
    assert not dialog.isModal()
    qtbot.mouseClick(
        dialog,
        Qt.MouseButton.LeftButton,
        pos=QPoint(-10, dialog.height() // 2),
    )
    assert not dialog.isVisible() and window.isVisible()
    qtbot.mouseClick(window.guide_button, Qt.MouseButton.LeftButton)
    assert dialog.isVisible()


def test_controls_refresh_and_arrows_bisect_the_step_gaps(qtbot, tmp_path):
    options = tmp_path / "dj2/options.txt"
    options.parent.mkdir()
    options.write_text("key_key.betterquesting.quests:41\nkey_key.inventory:18\n")
    window, dialog = _open_guide(qtbot, tmp_path)
    page = _select(qtbot, dialog, "guideCommands")
    scopes = page.findChild(QStackedWidget, "guideCommandScopes")
    qtbot.mouseClick(
        page.findChild(QPushButton, "guideCommand_dj2"), Qt.MouseButton.LeftButton
    )
    hint = dialog.findChild(QLabel, "questBookControl")
    assert "Ё / `" in hint.text()
    qtbot.waitUntil(hint.isVisible)
    steps = scopes.currentWidget().findChildren(QWidget, "questFlowStep")
    arrows = scopes.currentWidget().findChildren(QLabel, "questFlowArrow")
    assert len(steps) == 3 and len(arrows) == 2
    for index, arrow in enumerate(arrows):
        left, right = (step.geometry() for step in steps[index : index + 2])
        assert (
            abs(arrow.geometry().center().x() - (left.right() + right.left()) / 2) <= 1
        )
        assert abs(arrow.geometry().center().y() - left.center().y()) <= 1

    dialog.accept()
    options.write_text("key_key.betterquesting.quests:34:CONTROL\n")
    qtbot.mouseClick(window.guide_button, Qt.MouseButton.LeftButton)
    assert "Ctrl + G" in hint.text()


def test_unknown_pack_gets_the_common_guide_without_ftb_pages(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    future = replace(next(iter(load_profiles())), id="future_pack")
    dialog = PlayerGuideDialog(parent, [future])
    qtbot.addWidget(dialog)
    assert dialog.pages.count() == 2
    assert dialog.findChild(QStackedWidget, "guideCommandScopes").count() == 1


def test_rust_packs_share_claims_and_command_buttons_wrap(qtbot):
    window = Dashboard(include_horizon=True, include_pumpkin=True)
    qtbot.addWidget(window)
    window.resize(1060, 675)
    window.show()
    qtbot.mouseClick(window.guide_button, Qt.MouseButton.LeftButton)
    dialog = window.findChild(PlayerGuideDialog, "playerGuide")
    dialog.resize(725, 590)
    claims = _select(qtbot, dialog, "guideClaims_rust")
    assert sum(label.text() == "/claim" for label in claims.findChildren(QLabel)) == 1
    title = next(
        label
        for label in dialog.findChildren(QLabel)
        if label.text() == "Horizon и Pumpkin"
    )
    assert not title.wordWrap()
    page = _select(qtbot, dialog, "guideCommands")
    buttons = [
        page.findChild(QPushButton, f"guideCommand_{pack}")
        for pack in ("common", "dj2", "cte2", "horizon", "pumpkin")
    ]
    assert buttons[-1].y() > buttons[0].y()
    assert all(page.rect().contains(button.geometry()) for button in buttons)
    assert not page.findChildren(QToolButton)
    scopes = page.findChild(QStackedWidget, "guideCommandScopes")
    for index, button in enumerate(buttons):
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        assert scopes.currentIndex() == index and button.isChecked()


@pytest.mark.parametrize(
    ("profile", "homes", "request_seconds"),
    [(PUMPKIN, 3, 30), (HORIZON, 5, 60)],
    ids=["pumpkin", "horizon"],
)
def test_rust_pack_guide_lists_homes_and_travel(qtbot, profile, homes, request_seconds):
    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = PlayerGuideDialog(parent, [profile])
    qtbot.addWidget(dialog)
    dialog.show()
    page = _select(qtbot, dialog, "guideCommands")
    qtbot.mouseClick(
        page.findChild(QPushButton, f"guideCommand_{profile.id}"),
        Qt.MouseButton.LeftButton,
    )
    scopes = page.findChild(QStackedWidget, "guideCommandScopes")
    labels = {label.text() for label in scopes.currentWidget().findChildren(QLabel)}
    assert {
        "Дома",
        "Перемещение",
        "/sethome base",
        "/home base",
        "/homes",
        "/delhome base",
        "/spawn",
        "/rtp",
        "/tpa Alex",
        "/tpaccept",
        "/tpdeny",
        "/back",
    } <= labels
    assert any(f"до {homes} домов" in label for label in labels)
    assert any(f"действует {request_seconds} секунд" in label for label in labels)
