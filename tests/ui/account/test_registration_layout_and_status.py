import threading

import pytest
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QLabel, QPushButton, QTabWidget

from launcher.accounts import AccountError
from launcher.app import LauncherWindow
from tests.fixtures.ui.account.registration_layout_and_status import window

__all__ = ["window"]


def test_labels_center_on_inputs_and_nickname_uses_bundled_pixel_font(qtbot, window):
    window.auth_page.findChild(QTabWidget).setCurrentIndex(1)
    qtbot.waitUntil(
        lambda: all(
            abs(
                edit.parentWidget().layout().labelForField(edit).geometry().center().y()
                - edit.geometry().center().y()
            )
            <= 1
            for edit in (
                window.signup_name,
                window.signup_password,
                window.signup_repeat,
                window.invitation,
            )
        )
    )
    for edit in (
        window.signup_name,
        window.signup_password,
        window.signup_repeat,
        window.invitation,
    ):
        caption = edit.parentWidget().layout().labelForField(edit)
        assert abs(caption.geometry().center().y() - edit.geometry().center().y()) <= 1
    assert window.invitation.font().family() == "Rubik"
    assert window.invitation.font().weight() == QFont.Weight.Bold
    assert window.signup_name.font().family() == "Monocraft"
    window._authenticated(window.service.login("test_player", "test-password"))
    window.resize(1020, 680)
    qtbot.waitUntil(lambda: window.home_page.cards["dj2"].width() > 100)
    for pack_id, card in window.home_page.cards.items():
        description = card.findChild(QLabel, "description_" + pack_id)
        assert (
            description.fontMetrics().horizontalAdvance(description.text())
            <= description.width()
        )


def test_nickname_typing_accepts_legacy_java_alphabet_and_limits_length(window):
    name = window.signup_name
    for invalid in ("Игрок", "bad name", "ab.c", "user-01"):
        name.clear()
        name.insert(invalid)
        assert name.text() == ""
    name.insert("Abc_0123456789012")
    assert name.hasAcceptableInput() and len(name.text()) == 16
    name.clear()
    name.insert("ab")
    assert not name.hasAcceptableInput()
    with pytest.raises(AccountError):
        window.service.prepare_registration(
            name.text(), "lab-invitation", "fixture-passphrase"
        )


@pytest.mark.parametrize("tab", [0, 1])
def test_account_fields_fill_available_width_and_fit_placeholders(qtbot, window, tab):
    window.resize(1020, 680)
    window.auth_tabs.setCurrentIndex(tab)
    fields = (
        (
            window.signup_name,
            window.signup_password,
            window.signup_repeat,
            window.invitation,
        )
        if tab
        else (window.login_name, window.login_password)
    )
    button = (
        window.register_button if tab else window.findChild(QPushButton, "loginButton")
    )
    qtbot.waitUntil(lambda: button.isVisible() and button.width() > 200)
    for edit in fields:
        assert edit.geometry().right() == button.geometry().right()
        assert (
            edit.width()
            >= edit.fontMetrics().horizontalAdvance(edit.placeholderText()) + 32
        )


def test_small_registration_scrolls_instead_of_clipping_input_text(qtbot, window):
    window.auth_tabs.setCurrentIndex(1)
    window.resize(1020, 680)
    qtbot.waitUntil(lambda: window.height() == 680)
    for edit in (
        window.signup_name,
        window.signup_password,
        window.signup_repeat,
        window.invitation,
    ):
        assert edit.height() >= edit.sizeHint().height()
    assert window.register_button.height() >= window.register_button.sizeHint().height()
    window.auth_page.ensureWidgetVisible(window.register_button, 0, 8)
    viewport = window.auth_page.viewport()
    qtbot.waitUntil(
        lambda: viewport.rect().contains(
            window.register_button.mapTo(
                viewport, window.register_button.rect().bottomRight()
            )
        )
    )


def test_update_notice_has_space_above_social_links_at_minimum_size(qtbot, window):
    preview = LauncherWindow(
        window.service,
        auto_restore=False,
        update_warning="Не удалось проверить обновления. Используется рабочая версия лаунчера.",
    )
    qtbot.addWidget(preview)
    preview.resize(1020, 680)
    preview.show()
    notice = preview.findChild(QLabel, "launcherUpdateNotice")
    links = [
        preview.findChild(QLabel, "social_" + name)
        for name in ("youtube", "twitch", "kick", "telegram")
    ]
    qtbot.waitUntil(lambda: all(link.width() > 0 for link in links))
    assert (
        min(link.geometry().top() for link in links) - notice.geometry().bottom() >= 16
    )
    for widget in [notice, *links]:
        assert preview.rect().contains(widget.mapTo(preview, widget.rect().topLeft()))
        assert preview.rect().contains(
            widget.mapTo(preview, widget.rect().bottomRight())
        )


def test_online_poll_is_coalesced_and_unavailable_does_not_show_zero(qtbot, window):
    window._authenticated(window.service.login("test_player", "test-password"))
    release = threading.Event()
    calls = []

    def fetch():
        calls.append(True)
        release.wait(2)
        return {"servers": {"dj2": {"state": "online", "online": 1, "max": 20}}}

    window.server_status.fetcher = fetch
    assert window.server_status.timer.interval() == 15000
    window.server_status.refresh()
    window.server_status.refresh()
    release.set()
    qtbot.waitUntil(lambda: not window.server_status.busy)
    card = window.home_page.cards["dj2"]
    assert len(calls) == 1 and card.online_label.text() == "Онлайн: 1 / 20"
    window.server_status.fetcher = lambda: {
        "servers": {"dj2": {"state": "online", "online": 3, "max": 20}}
    }
    window.server_status.timer.timeout.emit()
    qtbot.waitUntil(lambda: card.online_label.text() == "Онлайн: 3 / 20")
    window._server_status_updated({"dj2": {"state": "offline"}})
    assert card.online_label.text() == "Сервер недоступен"
    window._server_status_updated(None)
    assert card.online_label.text() == "Онлайн недоступен"
