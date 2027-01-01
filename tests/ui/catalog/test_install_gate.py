import threading
from types import SimpleNamespace
from urllib.error import URLError
from uuid import uuid4

import pytest
from PySide6.QtCore import QObject, Qt

from launcher.accounts import AccountService
from launcher.activation import activate_existing, listen_for_activation
from launcher.app import LauncherWindow
from launcher.controller import InstallController
from launcher.game import GameRunner
from launcher.memory import MemorySnapshot
from launcher.releases import ReleaseError
from launcher.storage import FileSessionStore
from tests.fixtures.fakes import FakeDrasl


@pytest.mark.parametrize(
    ("server_state", "local_state"),
    [
        ("offline", {"state": "not_installed"}),
        ("stopped", {"state": "installed", "version": "0.2.2"}),
    ],
)
def test_unavailable_server_blocks_pack_actions_until_online(
    qtbot, tmp_path, monkeypatch, server_state, local_state
):
    monkeypatch.setattr(
        "launcher.dashboard.MemorySnapshot.read", lambda: MemorySnapshot(32768, 24000)
    )
    service = AccountService(FakeDrasl(), FileSessionStore(tmp_path / "session.json"))
    installer = SimpleNamespace(
        local_state=lambda pack_id: local_state if pack_id == "pumpkin" else {}
    )
    window = LauncherWindow(
        service,
        installer=installer,
        runner=GameRunner(tmp_path),
        auto_restore=False,
        include_pumpkin=True,
    )
    qtbot.addWidget(window)
    window._authenticated(service.login("test_player", "test-password"))
    card = window.home_page.cards["pumpkin"]
    installed = local_state["state"] == "installed"
    qtbot.waitUntil(
        lambda: (
            card.action.text() == ("Играть" if installed else "Скачать сборку")
            and card.action.isEnabled()
        )
    )
    before = card.memory.selected_mb
    calls = []
    monkeypatch.setattr(
        window.installation,
        "start",
        lambda pack_id, **options: calls.append((pack_id, options["play"])),
    )
    window._server_status_updated({"pumpkin": {"state": server_state}})
    assert not card.action.isEnabled()
    assert not card.memory.slider.isEnabled()
    assert card.state_label.text() == "Не установлена"
    assert card.action.text() == "Скачать сборку"
    assert window.home_page.cards["dj2"].action.isEnabled()
    assert window.home_page.cards["dj2"].memory.slider.isEnabled()
    qtbot.keyClick(card.memory.slider, Qt.Key.Key_Right)
    assert card.memory.selected_mb == before
    card.action.click()
    window._install("pumpkin")
    assert calls == []

    window._install_failed("pumpkin", ReleaseError("Загрузка приостановлена"))
    window._server_status_updated(None)
    assert not card.action.isEnabled()
    assert not card.memory.slider.isEnabled()

    online = {"pumpkin": {"state": "online", "online": 0, "max": 50}}
    window.installation.busy = True
    window._server_status_updated(online)
    assert not card.action.isEnabled()
    assert not card.memory.slider.isEnabled()
    window.installation.busy = False
    window._installation_idle()
    assert card.action.isEnabled()
    assert card.memory.slider.isEnabled()
    assert card.memory.selected_mb == before
    card.action.click()
    assert calls == [("pumpkin", installed)]


def test_offline_card_keeps_its_caption_after_reading_an_incomplete_download(
    qtbot, tmp_path
):
    gate = threading.Event()

    def local_state(pack_id):
        assert gate.wait(5)
        if pack_id == "pumpkin":
            return {"state": "incomplete", "install_complete": False}
        return {"state": "missing"}

    service = AccountService(FakeDrasl(), FileSessionStore(tmp_path / "session.json"))
    window = LauncherWindow(
        service,
        installer=SimpleNamespace(local_state=local_state),
        runner=GameRunner(tmp_path),
        auto_restore=False,
        include_pumpkin=True,
    )
    qtbot.addWidget(window)
    window._authenticated(service.login("test_player", "test-password"))
    card = window.home_page.cards["pumpkin"]
    try:
        window._server_status_updated(
            {"pumpkin": {"state": "online", "online": 0, "max": 50}}
        )
        assert card.action.text() == "Проверяем сборку…"
        assert not card.action.isEnabled()

        window._server_status_updated({"pumpkin": {"state": "offline"}})
        assert card.state_label.text() == "Не установлена"
        assert card.action.text() == "Скачать сборку"
        with qtbot.waitSignal(window.installation.states, timeout=5000) as checked:
            gate.set()
    finally:
        gate.set()
        assert window.installation.pool.waitForDone(5000)

    assert checked.args[0]["pumpkin"]["state"] == "incomplete"
    assert card.state_label.text() == "Не установлена"
    assert card.action.text() == "Скачать сборку"
    assert not card.action.isEnabled()
    assert not card.memory.slider.isEnabled()

    window._server_status_updated(
        {"pumpkin": {"state": "online", "online": 0, "max": 50}}
    )
    assert card.state_label.text() == "Загрузка не завершена"
    assert card.action.text() == "Продолжить загрузку"
    assert card.action.isEnabled()
    assert card.memory.slider.isEnabled()


def test_previously_installed_pack_repairs_and_launches_from_one_action(
    qtbot, tmp_path, monkeypatch
):
    service = AccountService(FakeDrasl(), FileSessionStore(tmp_path / "session.json"))
    installer = SimpleNamespace(
        local_state=lambda _pack: {"state": "incomplete", "install_complete": True}
    )
    window = LauncherWindow(
        service, installer=installer, runner=GameRunner(tmp_path), auto_restore=False
    )
    qtbot.addWidget(window)
    window._authenticated(service.login("test_player", "test-password"))
    calls = []
    monkeypatch.setattr(
        window.installation,
        "start",
        lambda pack_id, **options: calls.append((pack_id, options)),
    )
    card = window.home_page.cards["dj2"]
    qtbot.waitUntil(lambda: card.action.text() == "Проверить и играть")
    card.action.click()
    assert [(pack_id, options["play"]) for pack_id, options in calls] == [("dj2", True)]


@pytest.mark.parametrize(
    "error",
    [
        URLError("owned fixture offline"),
        ReleaseError("invalid signed manifest"),
        ReleaseError(
            "Нужно обновление лаунчера. Проверьте соединение и перезапустите OmkalityCraft."
        ),
    ],
)
def test_play_never_falls_back_to_cached_pack_when_manifest_check_fails(
    qtbot, tmp_path, error
):
    service = AccountService(FakeDrasl(), FileSessionStore(tmp_path / "session.json"))
    service.login("test_player", "test-password")
    session = service.store.path.read_bytes()
    artifact = tmp_path / "instances/dj2/mods/keep.jar"
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"owned installed sentinel")
    calls = []

    def fetch(_pack):
        calls.append("fetch")
        raise error

    def forbidden(*_args, **_kwargs):
        calls.append("install_or_launch")
        raise AssertionError("Manifest check must finish before preparation or launch")

    installer = SimpleNamespace(
        client=SimpleNamespace(fetch=fetch),
        cancel=threading.Event(),
        local_state=lambda _pack: {"state": "installed", "release": object()},
        directory=lambda _pack: artifact.parent.parent,
        install=forbidden,
    )
    parent = QObject()
    controller = InstallController(
        installer, service, SimpleNamespace(start=forbidden), parent
    )
    with qtbot.waitSignal(controller.failed, timeout=5000) as failed:
        controller.start("dj2", play=True)
    assert failed.args == ["dj2", error]
    assert calls == ["fetch"]
    assert controller.busy is False
    assert service.store.path.read_bytes() == session
    assert artifact.read_bytes() == b"owned installed sentinel"
    assert controller.pool.waitForDone(5000)


def test_previous_game_blocks_pack_changes_after_restart(qtbot, tmp_path):
    service = AccountService(FakeDrasl(), FileSessionStore(tmp_path / "session.json"))
    release = object()
    blocked = ReleaseError("Minecraft уже запущен.")
    calls = []

    def check(manifest):
        assert manifest is release
        calls.append("previous game")
        raise blocked

    def forbidden(*_args, **_kwargs):
        calls.append("install or launch")
        raise AssertionError("The running game must be checked before altering files")

    installer = SimpleNamespace(
        client=SimpleNamespace(fetch=lambda _pack: release),
        cancel=threading.Event(),
        install=forbidden,
    )
    runner = SimpleNamespace(ensure_stopped=check, start=forbidden)
    parent = QObject()
    controller = InstallController(installer, service, runner, parent)
    with qtbot.waitSignal(controller.failed, timeout=5000) as result:
        controller.start("dj2", play=True)
    assert result.args == ["dj2", blocked]
    assert calls == ["previous game"]
    assert controller.pool.waitForDone(5000)


@pytest.mark.parametrize(("exit_code", "visible"), [(0, True), (1, False)])
def test_launcher_dock_follows_the_hidden_game_lifecycle(
    qtbot, tmp_path, monkeypatch, exit_code, visible
):
    service = AccountService(FakeDrasl(), FileSessionStore(tmp_path / "session.json"))
    window = LauncherWindow(service, runner=GameRunner(tmp_path), auto_restore=False)
    qtbot.addWidget(window)
    seen = []
    monkeypatch.setattr("launcher.app.set_launcher_dock_visible", seen.append)
    result = None
    game = SimpleNamespace(
        startup=None,
        poll=lambda: result,
        diagnostics_done=threading.Event(),
        logging_failed=threading.Event(),
        log_path=tmp_path / "game.log",
        crash_report=None,
        crash_report_received=False,
    )
    if visible:
        window.show()
    window._installed(
        "dj2", SimpleNamespace(game=game, release=SimpleNamespace(version="2.23.4"))
    )
    assert window.isHidden() and seen == [False]
    result = exit_code
    game.diagnostics_done.set()
    window._poll_game()
    assert window.isVisible() and seen == [False, True]


@pytest.mark.parametrize("reopen", ["ipc", "finder"])
def test_reopening_during_play_shows_the_guide_without_another_game(
    qtbot, tmp_path, monkeypatch, reopen
):
    endpoint = f"omk-activation-test-{uuid4().hex}"
    monkeypatch.setattr("launcher.activation._endpoint", lambda: endpoint)
    dock = []
    monkeypatch.setattr("launcher.app.set_launcher_dock_visible", dock.append)
    service = AccountService(FakeDrasl(), FileSessionStore(tmp_path / "session.json"))
    installer = SimpleNamespace(local_state=lambda _: {"state": "not_installed"})
    window = LauncherWindow(
        service, installer=installer, runner=GameRunner(tmp_path), auto_restore=False
    )
    qtbot.addWidget(window)
    calls = []
    monkeypatch.setattr(window.installation, "start", lambda *a, **_: calls.append(a))
    listen_for_activation(window, window.show_existing_window)
    window._authenticated(service.login("test_player", "test-password"))
    window.show()
    qtbot.waitUntil(window.home_page.cards["dj2"].action.isEnabled)
    window._install("dj2")
    game = SimpleNamespace(poll=lambda: None, startup=None)
    window._installed(
        "dj2", SimpleNamespace(game=game, release=SimpleNamespace(version="2.23.4"))
    )
    assert window.isHidden()
    if reopen == "ipc":
        assert activate_existing()
    else:
        window._mac_activation(Qt.ApplicationState.ApplicationInactive)
        assert window.isHidden()
        window._mac_activation(Qt.ApplicationState.ApplicationActive)
    qtbot.waitUntil(window.isVisible)
    window._poll_game()
    assert dock and not any(dock)
    assert window.game is game
    assert all(not card.action.isEnabled() for card in window.home_page.cards.values())
    window.home_page.guide_button.click()
    assert window.home_page._guide_dialog.isVisible()
    window._install("cte2")
    assert calls == [("dj2",)]
    window.game_timer.stop()
    window.game = None


@pytest.mark.parametrize(
    "message",
    [
        "Не удалось проверить актуальную версию сборки. Проверьте соединение и повторите.",
        "Нужно обновление лаунчера. Проверьте соединение и перезапустите OmkalityCraft.",
    ],
    ids=["network", "launcher-minimum"],
)
def test_manifest_error_is_readable_on_minimum_launcher(qtbot, tmp_path, message):
    service = AccountService(FakeDrasl(), FileSessionStore(tmp_path / "session.json"))
    window = LauncherWindow(service, runner=GameRunner(tmp_path), auto_restore=False)
    qtbot.addWidget(window)
    window._authenticated(service.login("test_player", "test-password"))
    card = window.home_page.cards["dj2"]
    card.set_local_state({"state": "installed", "version": "2.21.3-omk.4"})
    # Transport has independent coverage; this test renders the supplied warning.
    window._install_failed("dj2", ReleaseError(message))
    window.resize(1020, 680)
    with qtbot.waitExposed(window):
        window.show()
    assert "Проверьте соединение" in card.state_label.text()
    assert card.state_label.wordWrap()
    assert card.action.text() == "Повторить"
    assert card.installed
    assert window.width() == 1020
    assert card.state_label.geometry().right() <= card.contentsRect().right()
