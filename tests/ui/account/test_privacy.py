from PySide6.QtWidgets import QPushButton, QTextBrowser

from launcher.accounts import AccountService
from launcher.app import LauncherWindow
from launcher.game import GameRunner
from launcher.memory import Preferences
from launcher.storage import FileSessionStore
from tests.fixtures.fakes import FakeDrasl


def test_reports_require_explicit_permission_and_a_supported_build(qtbot, tmp_path):
    origin = "https://example.test"
    service = AccountService(
        FakeDrasl(), FileSessionStore(tmp_path / "userdata/session.json")
    )
    for configured, previous, new in [
        (origin, False, True),
        (None, False, False),
        (origin, True, False),
        (origin, False, False),
    ]:
        runner = GameRunner(tmp_path, report_origin=configured)
        window = LauncherWindow(service, runner=runner, auto_restore=False)
        qtbot.addWidget(window)
        assert runner.report_origin == (origin if previous else None)
        window.show()
        window.findChild(QPushButton, "openPrivacy").click()
        dialog = window.privacy
        assert dialog.isVisible()
        assert "UUID" in dialog.findChild(QTextBrowser).toPlainText()
        assert dialog.reports.isEnabled() == bool(configured)
        assert dialog.reports.isChecked() == previous
        if new != previous or not configured:
            dialog.reports.click()
        assert runner.report_origin == (origin if new else None)
        assert dialog.reports.isChecked() == new
        dialog.accept()
        window.close()
    assert not service.client.calls


def test_cannot_enable_upload_if_preferences_write_fails(qtbot, tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("read-only")

    runner = GameRunner(tmp_path, report_origin="https://example.test")
    service = AccountService(
        FakeDrasl(), FileSessionStore(tmp_path / "userdata/session.json")
    )
    window = LauncherWindow(service, runner=runner, auto_restore=False)
    qtbot.addWidget(window)
    window.show()
    window.findChild(QPushButton, "openPrivacy").click()
    monkeypatch.setattr(Preferences, "save_reports", fail)
    window.privacy.reports.click()
    assert window.privacy.error.isVisible()
    assert not window.privacy.reports.isChecked()
    assert runner.report_origin is None
