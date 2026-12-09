"""One bounded installation/launch operation at a time; UI receives state signals."""

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QThreadPool, Signal, Slot

from launcher import horizon_game
from launcher.accounts import AccountService
from launcher.game import GameProcess, GameRunner, _game_environment
from launcher.horizon_profile import HORIZON
from launcher.install import InstallCancelled, Installer, Progress
from launcher.releases import Release
from launcher.tasks import Task


@dataclass(frozen=True)
class InstallationResult:
    """Report the installed release, instance directory and optional game process."""

    release: Release
    folder: Path
    game: GameProcess | None = None


class InstallController(QObject):
    """Run at most one pack operation and relay its state to Qt."""

    started = Signal(str)
    progress = Signal(str, object)
    completed = Signal(str, object)
    failed = Signal(str, object)
    states = Signal(object)

    def __init__(
        self,
        installer: Installer,
        service: AccountService,
        runner: GameRunner,
        parent: QObject,
    ) -> None:
        super().__init__(parent)
        self.installer, self.service, self.runner = installer, service, runner
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.busy = False
        self.active_pack: str | None = None
        self._task: Task | None = None
        self._state_task: Task | None = None

    def inspect(self, pack_ids: list[str]) -> None:
        """Read installed state for the requested pack IDs."""
        task = Task(
            lambda: {
                pack_id: self.installer.local_state(pack_id) for pack_id in pack_ids
            }
        )
        task.signals.completed.connect(self.states.emit)
        self._state_task = task
        self.pool.start(task)

    def start(self, pack_id: str, *, play: bool, memory_mb: int | None = None) -> None:
        """Schedule verification, installation and the requested game launch."""
        if self.busy:
            return
        self.busy, self.active_pack = True, pack_id
        self.installer.cancel.clear()
        self.started.emit(pack_id)

        def operation() -> InstallationResult:
            task.signals.progress.emit(Progress("Проверяем версию сборки", 0, 0))
            release = self.installer.client.fetch(pack_id)
            if self.installer.cancel.is_set():
                raise InstallCancelled("Загрузка приостановлена")
            self.runner.ensure_stopped(release)
            release, folder = self.installer.install_current(
                release, task.signals.progress.emit, clean_mods=pack_id != HORIZON.id
            )
            if pack_id == HORIZON.id:
                task.signals.progress.emit(Progress("Готовим ресурсы Horizon", 0, 0))
                horizon_game.prepare(
                    self.installer.root,
                    release,
                    folder,
                    _game_environment(self.installer.root),
                    self.installer.cancel,
                    lambda stage, done, total: task.signals.progress.emit(
                        Progress(stage, done, total)
                    ),
                )
            game = None
            if play:
                task.signals.progress.emit(Progress("Проверяем игровой вход", 0, 0))
                session = self.service.renew_for_game()
                task.signals.progress.emit(
                    Progress("Готовим настройки Minecraft", 0, 0)
                )
                game = self.runner.start(release, folder, session, memory_mb=memory_mb)
            return InstallationResult(release, folder, game)

        task = Task(operation)
        task.signals.progress.connect(lambda value: self.progress.emit(pack_id, value))
        task.signals.completed.connect(self._done)
        task.signals.failed.connect(self._failed)
        self._task = task
        self.pool.start(task)

    @Slot(object)
    def _done(self, result: InstallationResult) -> None:
        pack_id = self.active_pack
        self.busy, self._task, self.active_pack = False, None, None
        self.completed.emit(pack_id, result)

    @Slot(object)
    def _failed(self, error: Exception) -> None:
        pack_id = self.active_pack
        self.busy, self._task, self.active_pack = False, None, None
        self.failed.emit(pack_id, error)

    def cancel(self) -> None:
        """Ask the current installation to stop at a safe checkpoint."""
        self.installer.cancel.set()
