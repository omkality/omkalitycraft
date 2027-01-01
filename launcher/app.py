"""Portable desktop launcher with account and installation workflows."""

import errno
import json
import os
import socket
import sys
from collections.abc import Callable
from dataclasses import replace
from hashlib import blake2s
from pathlib import Path
from typing import Any, Self, override

from PySide6.QtCore import QLockFile, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QPaintEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from launcher.accounts import (
    PASSWORD_RANGE,
    AccountError,
    AccountService,
    AuthResult,
    PasswordChanged,
)
from launcher.activation import activate_existing, launcher_user, listen_for_activation
from launcher.branding import install_branding, title_header
from launcher.controller import InstallationResult, InstallController
from launcher.dashboard import Dashboard
from launcher.discord_presence import DiscordPresence
from launcher.game import GameProcess, GameRunner
from launcher.game_window import observe_screen
from launcher.install import Installer, ReleaseClient
from launcher.memory import MIN_MB, Preferences
from launcher.releases import ReleaseError
from launcher.server_status import ServerStatusController
from launcher.session import SessionStoreError
from launcher.skin_dialog import SkinDialog, SkinResetDialog
from launcher.skins import MAX_SKIN_BYTES, SkinError, decode_skin
from launcher.storage import FileSessionStore
from launcher.tasks import Task
from launcher.ui.crash_dialog import CrashDialog
from launcher.ui.game_loading import GameLoading
from launcher.ui.macos_dock import set_launcher_dock_visible
from launcher.ui.nickname import NicknameField
from launcher.ui.privacy import PrivacyDialog
from launcher.ui.social import SocialFooter
from launcher.ui.theme import ASSETS, STYLE, install_font
from launcher.version import VERSION
from launcher.widgets import BusyButton
from omk.accounts import MIN_PASSWORD_LENGTH
from omk.accounts.drasl import DraslClient, DraslError
from omk.observability.diagnostics import event, failure
from omk.shared.profiles import ServerProfile


def label(text: str, *, muted: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    widget.setProperty("muted", muted)
    return widget


def field(name: str, placeholder: str = "", *, password: bool = False) -> QLineEdit:
    widget = QLineEdit()
    widget.setObjectName(name)
    widget.setPlaceholderText(placeholder)
    widget.setMaxLength(256)
    if password:
        widget.setEchoMode(QLineEdit.EchoMode.Password)
    return widget


def nickname_field(name: str) -> QLineEdit:
    return NicknameField(name)


def auth_container() -> tuple[QWidget, QVBoxLayout]:
    page = QScrollArea()
    page.setFrameShape(QFrame.Shape.NoFrame)
    page.setWidgetResizable(True)
    page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content = QWidget()
    outer = QVBoxLayout(content)
    outer.setContentsMargins(0, 28, 0, 0)
    outer.addStretch(1)
    panel = QWidget()
    panel.setObjectName("authPanel")
    panel.setMaximumWidth(650)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(28, 26, 28, 26)
    layout.setSpacing(18)
    heading = label("Добро пожаловать")
    heading.setStyleSheet("font-size:23px")
    layout.addWidget(heading)
    row = QHBoxLayout()
    row.addStretch()
    row.addWidget(panel, 1)
    row.addStretch()
    outer.addLayout(row)
    outer.addStretch(2)
    page.setWidget(content)
    return page, layout


def button(
    text: str, name: str, action: Callable[[], Any], *, primary: bool = False
) -> QPushButton:
    widget = BusyButton(text)
    widget.setObjectName(name)
    widget.setProperty("primary", primary)
    widget.clicked.connect(action)
    return widget


class PasswordDialog(QDialog):
    """Collect and confirm new account credentials in a modal dialog."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Сменить пароль")
        self.setMinimumWidth(700)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(16)
        notice = label("Смена пароля завершит прежние сессии на всех устройствах.")
        notice.setObjectName("passwordChangeNotice")
        notice.setWordWrap(False)
        layout.addWidget(notice)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.old = field("oldPassword", password=True)
        self.new = field(
            "newPassword", f"Хотя бы {MIN_PASSWORD_LENGTH} символов", password=True
        )
        self.repeat = field("repeatPassword", password=True)
        form.addRow("Текущий пароль", self.old)
        form.addRow("Новый пароль", self.new)
        form.addRow("Ещё раз", self.repeat)
        layout.addLayout(form)
        # The fields inherit the dialog's stylesheet only after layout parenting.
        for edit in (self.old, self.new, self.repeat):
            edit.ensurePolished()
            caption = form.labelForField(edit)
            caption.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            caption.setFixedHeight(edit.sizeHint().height())
        self.error = label("")
        self.error.setProperty("error", True)
        layout.addWidget(self.error)
        controls = QHBoxLayout()
        save = QPushButton("Сохранить")
        save.setObjectName("savePassword")
        save.setProperty("primary", True)
        save.setDefault(True)
        save.clicked.connect(self._validate)
        cancel = QPushButton("Отмена")
        cancel.setObjectName("cancelPassword")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        controls.addWidget(save, 1)
        controls.addWidget(cancel, 1)
        layout.addLayout(controls)

    def _validate(self) -> None:
        if self.new.text() != self.repeat.text():
            self.error.setText("Новые пароли не совпадают.")
        elif not self.old.text() or len(self.new.text()) < MIN_PASSWORD_LENGTH:
            self.error.setText(
                f"Введите текущий пароль и новый пароль из {MIN_PASSWORD_LENGTH} или более символов."
            )
        else:
            self.accept()


class LauncherWindow(QMainWindow):
    """Own account, pack installation and running-game UI state."""

    first_painted = Signal()

    def __init__(
        self,
        service: AccountService,
        *,
        auto_restore: bool = True,
        installer: Installer | None = None,
        runner: GameRunner | None = None,
        update_warning: str = "",
        status_origin: str | None = None,
        discord_application_id: str | None = None,
        preview: ServerProfile | None = None,
        include_pumpkin: bool = False,
        include_horizon: bool = False,
    ) -> None:
        super().__init__()
        self._painted = False
        self.service = service
        self.diagnostic_root = runner.root if runner is not None else None
        store_path = getattr(service.store, "path", None)
        self.preferences = Preferences(
            store_path.parent / "preferences.json" if store_path is not None else None
        )
        install_font(QApplication.instance())
        install_branding(QApplication.instance())
        self.installation: InstallController | None = None
        self.game: GameProcess | None = None
        self.game_pack: str | None = None
        self._game_loading: GameLoading | None = None
        self.discord_presence = (
            DiscordPresence(self, discord_application_id, VERSION)
            if discord_application_id
            else None
        )
        if self.discord_presence is not None:
            QApplication.instance().aboutToQuit.connect(self.discord_presence.stop)
        self._close_after_install = False
        self._busy_button: BusyButton | None = None
        self.busy = False
        self._task: Task | None = None
        self._success: Callable[[Any], None] | None = None
        self._context = ""
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.setWindowTitle("OmkalityCraft · разработка")
        self.setMinimumSize(1020, 680)
        self.resize(1200, min(900, self.screen().availableGeometry().height() - 40))
        self.setStyleSheet(STYLE)
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(30, 24, 30, 24)
        layout.addLayout(self._privacy_header(runner))
        self.pages = QStackedWidget()
        self.auth_page = self._auth_page()
        self.home_page = self._home_page(
            installer, preview, include_pumpkin, include_horizon
        )
        for page in [self.auth_page, self.home_page]:
            self.pages.addWidget(page)
        layout.addWidget(self.pages, 1)
        self.status = label("")
        self.status.setObjectName("statusMessage")
        self.status.setProperty("error", True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)
        layout.addWidget(SocialFooter(update_warning))
        self.setCentralWidget(root)
        self._setup_server_status(
            status_origin,
            runner.default_server
            if preview is not None and runner is not None
            else None,
        )
        self._setup_installation(installer, runner)
        if auto_restore:
            QTimer.singleShot(0, self._restore)

    def _privacy_header(self, runner: GameRunner | None) -> QHBoxLayout:
        header = title_header()
        privacy = QPushButton("Конфиденциальность")
        privacy.setObjectName("openPrivacy")
        privacy.setProperty("quiet", True)
        header.addWidget(privacy)
        origin = getattr(runner, "report_origin", None)
        self.privacy: PrivacyDialog | None = None

        def apply_choice(enabled: bool) -> None:
            if runner is not None and origin:
                runner.report_origin = origin if enabled else None

        def show_policy() -> None:
            if self.privacy is None:
                self.privacy = PrivacyDialog(
                    self, self.preferences, available=bool(origin)
                )
                self.privacy.changed.connect(apply_choice)
            self.privacy.open()

        apply_choice(self.preferences.send_reports)
        privacy.clicked.connect(show_policy)
        return header

    @override
    def paintEvent(self, paint: QPaintEvent) -> None:
        super().paintEvent(paint)
        if not self._painted:
            self._painted = True
            self._show_launcher_presence()
            QTimer.singleShot(0, self, self.first_painted.emit)

    def _show_launcher_presence(self) -> None:
        if self.discord_presence is not None and self.game is None and self.isVisible():
            self.discord_presence.start(os.getpid())

    def _setup_server_status(
        self, origin: str | None, preview_target: tuple[str, int] | None
    ) -> None:
        self.server_status = ServerStatusController(
            self,
            origin=origin,
            preview_target=preview_target,
            active=lambda: (
                self.isVisible() and self.pages.currentWidget() == self.home_page
            ),
        )
        self.server_status.updated.connect(self._server_status_updated)

    def _setup_installation(
        self, installer: Installer | None, runner: GameRunner | None
    ) -> None:
        self.game_timer = QTimer(self)
        self.game_timer.setInterval(1500)
        self.game_timer.timeout.connect(self._poll_game)
        if QApplication.platformName() == "cocoa":
            QApplication.instance().applicationStateChanged.connect(
                self._mac_activation
            )
        if installer is not None and runner is not None:
            self.installation = InstallController(installer, self.service, runner, self)
            self.installation.progress.connect(self._install_progress)
            self.installation.completed.connect(self._installed)
            self.installation.failed.connect(self._install_failed)
            self.installation.states.connect(self._local_states)
            self.home_page.install_requested.connect(self._install)
            self.home_page.cancel_requested.connect(self.installation.cancel)
            self.installation.inspect(list(self.home_page.cards))
        else:
            for card in self.home_page.cards.values():
                card.action.setEnabled(False)

    def _align_form_labels(self) -> None:
        for caption, edit in self._form_labels:
            edit.ensurePolished()
            caption.setFixedHeight(edit.sizeHint().height())

    def _auth_page(self) -> QWidget:
        page, layout = auth_container()
        tabs = QTabWidget()
        self.auth_tabs = tabs
        layout.addWidget(tabs)
        signup, login = QWidget(), QWidget()
        for form_page in (signup, login):
            form_page.setProperty("authForm", True)
        signup_layout, login_layout = QFormLayout(signup), QFormLayout(login)
        for form in (signup_layout, login_layout):
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
            form.setFormAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            )
            form.setLabelAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
            form.setHorizontalSpacing(22)
            form.setVerticalSpacing(12)
        self.signup_name = nickname_field("signupName")
        self.signup_password = field(
            "signupPassword", PASSWORD_RANGE.capitalize(), password=True
        )
        self.signup_repeat = field(
            "signupPasswordRepeat", "Введите пароль ещё раз", password=True
        )
        self.invitation = field("invitationCode", "Код от владельца проекта")
        signup_layout.addRow("Ник", self.signup_name)
        signup_layout.addRow("Пароль", self.signup_password)
        signup_layout.addRow("Ещё раз", self.signup_repeat)
        signup_layout.addRow("Приглашение", self.invitation)
        self.show_signup_password = QCheckBox("Показать пароль")
        self.show_signup_password.setObjectName("showSignupPassword")
        self.show_signup_password.toggled.connect(self._show_signup_password)
        signup_layout.addRow("", self.show_signup_password)
        self.register_button = button(
            "Создать аккаунт и войти", "registerButton", self._register, primary=True
        )
        signup_layout.addRow(self.register_button)
        self.retry_login = button(
            "Попробовать войти",
            "retryRegistrationLogin",
            self._login_registration,
        )
        self.retry_login.hide()
        signup_layout.addRow(self.retry_login)
        self.invitation.returnPressed.connect(self._register)
        self.login_name = nickname_field("loginName")
        self.login_password = field("loginPassword", password=True)
        login_layout.addRow("Ник", self.login_name)
        login_layout.addRow("Пароль", self.login_password)
        login_layout.addRow(button("Войти", "loginButton", self._login, primary=True))
        login_layout.addRow(
            button("Не помню пароль", "recoveryHelp", self._recovery_help)
        )
        self.login_password.returnPressed.connect(self._login)
        self._form_labels = []
        for form, inputs in (
            (
                signup_layout,
                (
                    self.signup_name,
                    self.signup_password,
                    self.signup_repeat,
                    self.invitation,
                ),
            ),
            (login_layout, (self.login_name, self.login_password)),
        ):
            for edit in inputs:
                self._form_labels.append((form.labelForField(edit), edit))
        QTimer.singleShot(0, self, self._align_form_labels)
        tabs.addTab(login, "Уже есть аккаунт")
        tabs.addTab(signup, "Первый вход")
        return page

    def _home_page(
        self,
        installer: Installer | None,
        preview: ServerProfile | None,
        include_pumpkin: bool,
        include_horizon: bool,
    ) -> Dashboard:
        page = Dashboard(
            self.preferences,
            instance_directory=getattr(installer, "directory", None),
            preview=preview,
            include_pumpkin=include_pumpkin,
            include_horizon=include_horizon,
        )
        page.message.connect(self.status_message)
        self.greeting = page.greeting
        self.skin_preview = page.skin_preview
        page.upload_button.clicked.connect(self._choose_skin)
        page.reset_skin_button.clicked.connect(self._reset_skin)
        page.change_password.clicked.connect(self._change_password)
        return page

    def status_message(self, message: str) -> None:
        """Show an operation result or error in the main window."""
        self.status.setText(message)

    def _local_states(self, states: dict) -> None:
        for pack_id, state in states.items():
            card = self.home_page.cards[pack_id]
            if card.profile.status != "planned":
                card.set_local_state(state)
        self._refresh_pack_controls()

    def _install(self, pack_id: str) -> None:
        if (
            self.busy
            or self.game is not None
            or self.installation is None
            or self.installation.busy
        ):
            return
        self.status.clear()
        pack_card = self.home_page.cards[pack_id]
        if pack_card.server_block_reason is not None:
            self.status.setText(pack_card.server_block_reason)
            return
        if not pack_card.action.isEnabled():
            return
        memory_mb = (
            pack_card.memory.selected_mb
            if pack_card.profile.loader != "horizon"
            else None
        )
        if memory_mb is not None and memory_mb < MIN_MB:
            self.status.setText("Недостаточно памяти для запуска этой сборки.")
            return
        self.home_page.upload_button.setEnabled(False)
        self.home_page.reset_skin_button.setEnabled(False)
        self.home_page.change_password.setEnabled(False)
        for card in self.home_page.cards.values():
            card.action.setEnabled(False)
            card.memory.setEnabled(False)
        pack_card.action.set_busy(True, "Подготавливаем…")
        if pack_card.installed:
            observe_screen(QApplication.instance())
        self.installation.start(pack_id, play=pack_card.installed, memory_mb=memory_mb)

    def _install_progress(self, pack_id: str, progress) -> None:
        self.home_page.cards[pack_id].update_progress(progress)

    def _installation_idle(self) -> None:
        self.home_page.upload_button.setEnabled(True)
        self.home_page.reset_skin_button.setEnabled(True)
        self.home_page.change_password.setEnabled(True)
        self._refresh_pack_controls()

    def _refresh_pack_controls(self) -> None:
        installation = self.installation
        idle = self.game is None and (installation is None or not installation.busy)
        for card in self.home_page.cards.values():
            card.refresh_controls(idle=idle, has_installer=installation is not None)

    def _installed(self, pack_id: str, result: InstallationResult) -> None:
        if self.diagnostic_root is not None:
            event(
                self.diagnostic_root,
                "pack_prepared",
                pack=pack_id,
                pack_version=result.release.version,
            )
        card = self.home_page.cards[pack_id]
        card.finished(success=True, version=result.release.version)
        if result.game is None:
            self._installation_idle()
        else:
            game = result.game
            self.game, self.game_pack = game, pack_id
            card.action.setText("Игра запущена")
            card.action.setEnabled(False)
            self.skin_preview.animation.pause()
            if self.discord_presence is not None and game.poll() is None:
                pid = game.process.pid
                self.discord_presence.start(pid, lambda: game.presence.activity(pid))
            self.game_timer.start()
            self._hide_for_game()
            if game.startup is not None:
                self._game_loading = GameLoading(self, game)
        if self._close_after_install:
            self.close()

    def _install_failed(self, pack_id: str, error: Exception) -> None:
        if self.diagnostic_root is not None:
            failure(self.diagnostic_root, "install:" + pack_id, error)
        message = (
            str(error)
            if isinstance(error, ReleaseError)
            else "Не удалось подготовить игру. Повторите попытку."
        )
        self.home_page.cards[pack_id].finished(success=False, message=message)
        self._installation_idle()
        if self.service.current is None:
            self.pages.setCurrentWidget(self.auth_page)
        if self._close_after_install:
            self.close()

    def _poll_game(self) -> None:
        game = self.game
        if game is None:
            return
        code = game.poll()
        if code is None:
            # AppKit can refuse the initial change during an activation transition.
            set_launcher_dock_visible(False)
            return
        if self._game_loading is not None:
            self._game_loading.stop()
            self._game_loading.deleteLater()
            self._game_loading = None
        if self.discord_presence is not None:
            self.discord_presence.stop()
        if not game.diagnostics_done.is_set():
            return
        crash_directory = game.log_path.parent if code else None
        if game.crash_report is not None:
            crash_directory = game.crash_report.parent
        card = self.home_page.cards[self.game_pack]
        self.game, self.game_pack = None, None
        self.game_timer.stop()
        card.finished(success=True)
        self._installation_idle()
        self.skin_preview.animation.resume()
        if crash_directory is None and game.logging_failed.is_set():
            self.status.setText(
                "Не удалось записать журнал игры. Проверьте свободное место и доступ к папке лаунчера."
            )
        if self._close_after_install and self.isHidden():
            self.close()
            QApplication.instance().quit()
            return
        set_launcher_dock_visible(True)
        self.show()
        self._show_launcher_presence()
        if crash_directory is not None:
            CrashDialog(
                crash_directory, self, report_received=game.crash_report_received
            ).open()

    def _show_signup_password(self, visible: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        self.signup_password.setEchoMode(mode)
        self.signup_repeat.setEchoMode(mode)

    def _register(self) -> None:
        if self.busy:
            return
        if self.signup_password.text() != self.signup_repeat.text():
            self.status.setText("Пароли не совпадают.")
            self.signup_repeat.setFocus()
            return
        try:
            registration = self.service.prepare_registration(
                self.signup_name.text(),
                self.invitation.text(),
                self.signup_password.text(),
            )
        except AccountError as error:
            self.status.setText(str(error))
            return
        self.retry_login.hide()
        self._start(
            lambda: self.service.register(registration), self._authenticated, "register"
        )

    def _login_registration(self) -> None:
        name, password = self.signup_name.text(), self.signup_password.text()
        self._start(
            lambda: self.service.login(name, password), self._authenticated, "login"
        )

    def _login(self) -> None:
        name, password = self.login_name.text(), self.login_password.text()
        self.login_password.clear()
        self._start(
            lambda: self.service.login(name, password), self._authenticated, "login"
        )

    def _restore(self) -> None:
        self._start(self.service.restore, self._restored, "restore")

    def _restored(self, result: AuthResult | None) -> None:
        if result is not None:
            self._authenticated(result)
        else:
            self.pages.setCurrentWidget(self.auth_page)
            self.auth_tabs.setCurrentIndex(1)

    def _authenticated(self, result: AuthResult) -> None:
        self.signup_password.clear()
        self.signup_repeat.clear()
        self.show_signup_password.setChecked(False)
        self.retry_login.hide()
        self.login_password.clear()
        self.invitation.clear()
        self.greeting.setText(f"Привет, {result.session.player_name}!")
        self.pages.setCurrentWidget(self.home_page)
        self.server_status.refresh()
        if result.skin_png is not None:
            self.skin_preview.set_skin(result.skin_png, result.skin_model)
        else:
            self.skin_preview.reset_skin()
        self.status.setText(
            ""
            if result.remembered
            else "Вход выполнен, но запомнить его не удалось. Проверьте доступ к папке лаунчера."
        )

    def _server_status_updated(self, statuses) -> None:
        for pack_id, card in self.home_page.cards.items():
            card.set_server_status(
                statuses.get(pack_id, False) if statuses is not None else None
            )
        self._refresh_pack_controls()

    def _choose_skin(self) -> None:
        if self.busy:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите PNG-скин", "", "PNG (*.png)"
        )
        if not path:
            return
        try:
            with Path(path).open("rb") as file:
                png = file.read(MAX_SKIN_BYTES + 1)
            skin = decode_skin(png)
            png = skin.png
        except (OSError, AccountError, SkinError) as error:
            self._failed(error)
            return
        dialog = SkinDialog(skin, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        model = dialog.model

        def done(_: Any) -> None:
            self.skin_preview.set_skin(png, model)
            self.status.setText("Скин загружен")

        self._start(lambda: self.service.upload_skin(png, model), done, "skin")

    def _reset_skin(self) -> None:
        if self.busy or (self.installation is not None and self.installation.busy):
            return
        dialog = SkinResetDialog(self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if not accepted:
            return

        def done(_: Any) -> None:
            self.skin_preview.reset_skin()
            self.status.setText("Скин сброшен")

        self._start(self.service.reset_skin, done, "skin_reset")

    def _change_password(self) -> None:
        dialog = PasswordDialog(self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        old, new = dialog.old.text(), dialog.new.text()
        dialog.old.clear()
        dialog.new.clear()
        dialog.repeat.clear()
        dialog.deleteLater()
        if not accepted:
            return
        self._start(
            lambda: self.service.change_password(old, new),
            self._authenticated,
            "password",
        )

    def _recovery_help(self) -> None:
        QMessageBox.information(
            self,
            "Восстановление доступа",
            "Используйте выданный при регистрации пароль. Если он потерян вместе с сохранённым входом, "
            "обратитесь к владельцу сервера. Восстановление потребует подтверждения владельца аккаунта; "
            "одного ника недостаточно.",
        )

    def _start(
        self, operation: Callable[[], Any], success: Callable[[Any], None], context: str
    ) -> None:
        if self.busy or (self.installation is not None and self.installation.busy):
            return
        self.busy, self._success, self._context = True, success, context
        if self.diagnostic_root is not None:
            event(self.diagnostic_root, "operation_started", context=context)
        self.pages.setEnabled(False)
        self.progress.show()
        self.status.setText("Соединяемся…")
        names = {
            "login": "loginButton",
            "register": "registerButton",
            "skin": "uploadSkin",
            "skin_reset": "resetSkin",
            "password": "changePassword",
        }
        self._busy_button = self.findChild(BusyButton, names.get(context, ""))
        if self._busy_button is not None:
            self._busy_button.set_busy(True, "Подождите…")

        def with_skin():
            result = operation()
            if isinstance(result, AuthResult):
                try:
                    skin = self.service.client.skin_profile(result.session.player_uuid)
                    if skin is not None:
                        result = replace(result, skin_png=skin[0], skin_model=skin[1])
                except (
                    OSError,
                    DraslError,
                    ValueError,
                    KeyError,
                    TypeError,
                    AttributeError,
                ):
                    pass  # A texture outage must not invalidate a successful login.
            return result

        task = Task(with_skin)
        task.signals.completed.connect(self._completed)
        task.signals.failed.connect(self._failed)
        self._task = task
        self.pool.start(task)

    def _idle(self) -> None:
        self.busy = False
        if self._busy_button is not None:
            self._busy_button.set_busy(False)
            self._busy_button = None
        self.pages.setEnabled(True)
        self.progress.hide()
        self._task = None
        self.status.clear()

    def _completed(self, result: Any) -> None:
        success, self._success = self._success, None
        self._idle()
        if success is not None:
            success(result)

    def _failed(self, error: Exception) -> None:
        if self.diagnostic_root is not None:
            failure(self.diagnostic_root, self._context, error)
        self._success = None
        self._idle()
        if self._context == "register":
            self.retry_login.show()
        if isinstance(error, PasswordChanged) or (
            self.pages.currentWidget() == self.home_page
            and self.service.current is None
        ):
            self.pages.setCurrentWidget(self.auth_page)
        if isinstance(error, (AccountError, SessionStoreError, SkinError)):
            message = str(error)
        elif isinstance(error, DraslError):
            if error.status == 429:
                message = "Слишком много попыток. Подождите немного и повторите."
            elif error.status in {400, 401, 403} and self._context == "register":
                message = (
                    "Приглашение недействительно или уже использовано, либо ник занят. "
                    "Если аккаунт уже создан, попробуйте войти."
                )
            elif error.status in {400, 401, 403}:
                message = (
                    "Вход не подтверждён. Проверьте ник и пароль или войдите заново."
                )
            else:
                message = "Сервис временно недоступен. Повторите попытку позже."
        elif isinstance(error, OSError):
            message = "Не удалось соединиться с сервером или открыть файл. Сохранённый вход не удалён."
        else:
            message = "Не удалось выполнить действие. Повторите попытку."
        self.status.setText(message)

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        """Delay closure while the launcher still owns active work."""
        if self.installation is not None and self.installation.busy:
            self._close_after_install = True
            self.installation.cancel()
            event.ignore()
        elif self.game is not None and self.game.poll() is None:
            self._hide_for_game()
            event.ignore()
        elif self.busy:
            self.status.setText("Дождитесь завершения текущего действия.")
            event.ignore()
        else:
            event.accept()

    def _hide_for_game(self) -> None:
        self.hide()
        set_launcher_dock_visible(False)

    def _mac_activation(self, state: Qt.ApplicationState) -> None:
        # Finder may activate the existing app without starting a second process.
        if (
            state == Qt.ApplicationState.ApplicationActive
            and self.game is not None
            and self.isHidden()
            and self.game.poll() is None
        ):
            self.show_existing_window()

    def show_existing_window(self) -> None:
        """Restore the window so the guide is available during a game."""
        # A player may reopen the guide without leaving the running game.
        set_launcher_dock_visible(self.game is None)
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.server_status.refresh()
        self.raise_()
        self.activateWindow()


def instance_lock(data_dir: Path, name: str = "launcher.lock") -> QLockFile | None:
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = QLockFile(str(data_dir / name))
    lock.setStaleLockTime(0)
    return lock if lock.tryLock(0) else None


def _user_lock(name: str) -> socket.socket | None:
    # Reserve a loopback address without listening, so the OS releases it on exit.
    digest = blake2s(
        f"OmkalityCraft/{launcher_user()}".encode(), digest_size=2
    ).digest()
    port = 20_000 + 2 * (int.from_bytes(digest) % 6000) + (name == "bootstrap.lock")
    lease = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            lease.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        lease.bind(("127.0.0.1", port))
    except OSError as error:
        lease.close()
        if error.errno in {errno.EADDRINUSE, 10048, 10013}:
            return None
        raise
    return lease


class LauncherLocks:
    """Reserve one launcher per user and hold the compatible lock in the install."""

    def __init__(self, lease: socket.socket, local: QLockFile) -> None:
        self.lease = lease
        self.local = local

    @classmethod
    def acquire(cls, local: Path, name: str = "launcher.lock") -> Self | None:
        """Lock the portable installation and reserve its per-user slot."""
        lease = _user_lock(name)
        if lease is None:
            return None
        try:
            lock = instance_lock(local, name)
        except OSError:
            lease.close()
            raise
        if lock is None:
            lease.close()
            return None
        return cls(lease, lock)

    def unlock(self) -> None:
        """Release the lock pair before an authenticated launcher handoff."""
        self.local.unlock()
        self.lease.close()


def run_launcher(
    auth_url: str,
    data_dir: Path,
    *,
    api_url: str | None = None,
    root: Path | None = None,
) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    try:
        lock = LauncherLocks.acquire(data_dir)
        if lock is None:
            if activate_existing():
                return 0
            QMessageBox.information(None, "OmkalityCraft", "Лаунчер уже открыт.")
            return 2
        service = AccountService(
            DraslClient(auth_url), FileSessionStore(data_dir / "session.json")
        )
    except OSError, ValueError:
        QMessageBox.warning(
            None,
            "OmkalityCraft",
            "Не удалось открыть папку данных или настроить адрес авторизации.",
        )
        return 2
    root = root or data_dir.parent
    installer = None
    if api_url is not None:
        keys = json.loads((ASSETS / "release-keys.json").read_text(encoding="utf-8"))
        installer = Installer(root, ReleaseClient(api_url, keys))
    window = LauncherWindow(
        service, installer=installer, runner=GameRunner(root), status_origin=api_url
    )
    listen_for_activation(window, window.show_existing_window)
    window.show()
    try:
        return app.exec()
    finally:
        lock.unlock()
