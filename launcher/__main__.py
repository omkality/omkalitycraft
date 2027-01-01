"""Portable distribution entry point, including automatic startup updates."""

import argparse
import json
import queue
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from launcher.accounts import AccountService
from launcher.activation import activate_existing, listen_for_activation
from launcher.app import LauncherLocks, LauncherWindow
from launcher.branding import install_branding
from launcher.discord_presence import APPLICATION_ID
from launcher.game import GameRunner
from launcher.horizon_profile import HORIZON, HORIZON_BINARIES
from launcher.install import Installer, Progress, ReleaseClient, current_platform
from launcher.paths import default_data_dir
from launcher.pumpkin_preview import PUMPKIN, check_preview
from launcher.storage import FileSessionStore
from launcher.ui.macos_dock import set_launcher_dock_visible
from launcher.ui.startup import StartupWindow
from launcher.ui.theme import ASSETS, install_font
from launcher.update.portable import bootstrap_processes
from launcher.updater import LauncherUpdater, acknowledge_health
from launcher.version import VERSION
from omk.accounts.drasl import DraslClient
from omk.observability.diagnostics import event, failure


def _startup(app: QApplication, operation):
    splash = StartupWindow()
    splash.show()
    messages: queue.SimpleQueue[Progress] = queue.SimpleQueue()
    result: list = []

    def work():
        try:
            result.append(operation(messages.put))
        except Exception as error:
            result.append(error)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    while worker.is_alive():
        while not messages.empty():
            splash.set_status(messages.get())
        app.processEvents()
        time.sleep(0.015)
    splash.close()
    app.processEvents()
    return result[0]


def _arguments():
    parser = argparse.ArgumentParser(prog="OmkalityCraft")
    parser.add_argument("--root", type=Path, default=default_data_dir().parent)
    parser.add_argument("--health-file", type=Path)
    parser.add_argument("--health-nonce")
    args = parser.parse_args()
    return args


def _bootstrap_lock(root: Path, handoff: bool):
    if handoff:
        return None
    lock = LauncherLocks.acquire(root / "userdata/updates", "bootstrap.lock")
    if lock is None:
        raise OSError("Another bootstrap is running")
    return lock


def _startup_locks(root: Path, handoff: bool):
    bootstrap = _bootstrap_lock(root, handoff)
    try:
        return bootstrap, LauncherLocks.acquire(root / "userdata")
    except OSError:
        if bootstrap is not None:
            bootstrap.unlock()
        raise


def _update_before_window(app: QApplication, updater: LauncherUpdater, lock):
    warning = ""
    result = _startup(app, updater.prepare)
    if isinstance(result, Exception):
        failure(updater.root, "launcher_update", result)
        warning = (
            "Не удалось проверить обновления. Используется рабочая версия лаунчера."
        )
    update = result if not isinstance(result, Exception) else None
    attempted = set()
    for _ in range(3):
        if update is None:
            update = _startup(app, updater.recover)
            if isinstance(update, Exception):
                failure(updater.root, "launcher_repair", update)
                break
        if update is None or update.digest in attempted:
            break
        attempted.add(update.digest)
        lock.unlock()

        def handoff(progress, target=update):
            progress(Progress("Запускаем и проверяем новую версию…", 0, 0))
            return updater.handoff(target)

        outcome = _startup(app, handoff)
        if outcome is True:
            return 0, lock, warning
        event(updater.root, "launcher_handoff_failed")
        lock = LauncherLocks.acquire(updater.root / "userdata")
        if lock is None:
            return 2, lock, warning
        update = None
    return None, lock, warning


def _create_window(root: Path, config: dict, update_warning: str) -> LauncherWindow:
    preview_port = config.get("pumpkin_preview_port")
    horizon_preview = config.get("horizon_preview") is True
    if preview_port is not None:
        check_preview(config["auth_url"], config["api_url"], preview_port)
    keys = json.loads((ASSETS / "release-keys.json").read_text(encoding="utf-8"))
    service = AccountService(
        DraslClient(config["auth_url"]),
        FileSessionStore(root / "userdata/session.json"),
    )
    installer = Installer(
        root,
        ReleaseClient(
            config["api_url"],
            keys,
            minimum_generations=config.get("minimum_pack_generations"),
            download_mirrors=config.get("download_mirrors", ()),
        ),
    )
    report_origin = (
        config["api_url"] if config.get("send_client_reports") is True else None
    )
    return LauncherWindow(
        service,
        installer=installer,
        runner=GameRunner(
            root,
            report_origin=report_origin,
            default_server=("127.0.0.1", preview_port)
            if preview_port is not None
            else None,
        ),
        status_origin=config["api_url"],
        update_warning=update_warning,
        discord_application_id=APPLICATION_ID
        if preview_port is None and not horizon_preview
        else None,
        preview=HORIZON
        if horizon_preview
        else PUMPKIN
        if preview_port is not None
        else None,
        include_pumpkin=config.get("include_pumpkin") is True,
        include_horizon=(
            config.get("include_horizon") is True
            and current_platform() in HORIZON_BINARIES
        ),
    )


def _finish_startup(updater: LauncherUpdater, args, app: QApplication):
    root = updater.root
    event(root, "launcher_window_painted", version=VERSION, qt=app.platformName())
    if args.health_file is None:
        return None
    parents = bootstrap_processes(root)
    acknowledge_health(root, args.health_file, args.health_nonce or "")
    cleanup = threading.Thread(
        target=updater.cleanup_after_start,
        args=(parents,),
        name="launcher-update-cleanup",
    )
    cleanup.start()
    return cleanup


def main() -> int:
    args = _arguments()
    root = args.root.resolve()
    event(root, "launcher_started", version=VERSION)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    install_branding(app)
    install_font(app)
    app.setQuitOnLastWindowClosed(False)
    try:
        bootstrap_lock, lock = _startup_locks(root, args.health_file is not None)
    except OSError:
        if args.health_file is None and activate_existing():
            return 0
        QMessageBox.information(
            None,
            "OmkalityCraft",
            "Лаунчер уже запускается или папка данных недоступна.",
        )
        return 2
    if lock is None:
        if bootstrap_lock is not None:
            bootstrap_lock.unlock()
        if args.health_file is None and activate_existing():
            return 0
        QMessageBox.information(None, "OmkalityCraft", "Лаунчер уже открыт.")
        return 2
    cleanup = None
    try:
        set_launcher_dock_visible(True)
        config = json.loads((ASSETS / "deployment.json").read_text(encoding="utf-8"))
        updater = LauncherUpdater(
            root, config["api_url"], (ASSETS / "tuf-root.json").read_bytes(), VERSION
        )
        update_warning = ""
        if args.health_file is None:
            exit_code, lock, update_warning = _update_before_window(app, updater, lock)
            if exit_code is not None:
                return exit_code
        window = _create_window(root, config, update_warning)
        window.setWindowTitle(f"OmkalityCraft · {VERSION}")

        def window_ready():
            nonlocal cleanup
            cleanup = _finish_startup(updater, args, app)

        window.first_painted.connect(window_ready)
        listen_for_activation(window, window.show_existing_window)
        window.show()

        # Closing the launcher while the game runs keeps the instance lock held.
        def maybe_quit():
            if not window.isVisible() and window.game is None and not window.busy:
                app.quit()

        timer = QTimer()
        timer.timeout.connect(maybe_quit)
        timer.start(500)
        return app.exec()
    except OSError, ValueError, KeyError:
        QMessageBox.warning(
            None,
            "OmkalityCraft",
            "Не удалось открыть настройки лаунчера. Проверьте файлы дистрибутива.",
        )
        return 2
    finally:
        if cleanup is not None:
            cleanup.join()
        if lock is not None:
            lock.unlock()
        if bootstrap_lock is not None:
            bootstrap_lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
