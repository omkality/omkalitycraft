"""Power controls which require a verified live backup before any shutdown."""

import os
import re
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from omk.deployment.ingress import operations_clear
from omk.labs.recovery.recovery_console import command
from omk.owner import (
    admin_backups,
    admin_maintenance,
    cte2_reset,
    horizon_console,
    horizon_reset,
    pumpkin_backup,
)
from omk.owner.admin import AdminError
from omk.owner.cold_world_reset import systemctl
from omk.owner.game_adapter import FORGE120, is_pumpkin, player_roster
from omk.owner.horizon_console import is_horizon
from omk.shared.server_state import stopped_marker

ACTIONS = {"server-start", "server-stop"}


class BackupFailed(AdminError):
    """Report that the power operation did not get as far as a stop request."""


@dataclass(frozen=True)
class Snapshot:
    """Identify one running or stopped incarnation of a configured game."""

    running: bool
    generation: str


class ManagedPower:
    """Bind the allowlisted game to its existing runtime controller."""

    def __init__(self, config, server):
        self.config = config
        self.server = server
        self.root = config.servers[server]
        endpoint = config.game_consoles.get(server)
        self.unit = None
        self.gates = ()
        self.adapter = getattr(endpoint, "adapter", None)
        if self.adapter == FORGE120:
            self.container = cte2_reset.Forge120ResetAdapter(config, server)
            self.unit = cte2_reset.GAME_UNIT
            self.gates = cte2_reset.GATE_UNITS
        elif is_pumpkin(endpoint) or is_horizon(endpoint):
            product = "horizon" if is_horizon(endpoint) else "pumpkin"
            self.unit = f"omk-{product}@{server}.service"
        elif server in config.recovery_consoles:
            admin_backups.local_engine()
            self.target = admin_backups.target_for(config, server)
            self.binding = admin_maintenance.binding(config, server)
        else:
            raise AdminError("У сервера нет настроенного управления запуском.")

    def snapshot(self):
        """Read the actual service or container state and its invocation."""
        if self.adapter == FORGE120:
            container, _, state = self.container._snapshot()
            if state["Status"] not in {"running", "exited"}:
                raise AdminError("Контейнер CTE2 меняет состояние.")
            return Snapshot(state["Running"], f"{container}/{state['StartedAt']}")
        if self.unit is not None:
            status = horizon_reset._state(self.unit, self.root)
            active, generation = status["ActiveState"], status["InvocationID"]
            if active not in {"active", "inactive"} or (
                active == "active" and not re.fullmatch(r"[a-f0-9]{32}", generation)
            ):
                raise AdminError("Служба меняет состояние.")
            return Snapshot(active == "active", generation)
        status = admin_maintenance.snapshot(self.target, self.binding)
        return Snapshot(status["running"], f"{status['container']}/{status['started']}")

    def backup(self, original, progress):
        """Capture a live backup without invoking any power operation."""
        if self.unit and self.unit.startswith("omk-pumpkin@"):
            result = pumpkin_backup.create_live(
                self.config, self.server, self.unit, original.generation, progress
            )
            if result.get("verified") is not True:
                raise BackupFailed("Копия Pumpkin не подтверждена.")
            return result["id"]
        from omk.owner.panels import owner_backups  # noqa: PLC0415

        archive = owner_backups.create(self.config, self.server)
        if not archive.path:
            raise BackupFailed("Архив не подтверждён.")
        return archive.path

    def stop(self, original):
        """Close the bound runtime once after the verified backup."""
        if self.unit:
            # Prevent the on-demand ingress socket from starting an off instance.
            if self.gates:
                socket, worker = self.gates
                systemctl("disable", "--now", socket, timeout=160)
                systemctl("stop", worker, timeout=160)
            systemctl("disable", "--now", self.unit, timeout=160)
            if self.snapshot().running or any(
                cte2_reset._active(gate) for gate in self.gates
            ):
                raise AdminError("Остановка сервера не подтверждена.")
            return

        from omk.owner.maintenance.maintenance_console import stop  # noqa: PLC0415

        endpoint, token = admin_maintenance.credential(self.config, self.server)
        stop(endpoint, token)
        wait_until(lambda: self.snapshot() == Snapshot(False, original.generation), 160)

    def start(self, original):
        """Start the allowlisted service or the same stopped container once."""
        limit, interval = 240, 0.5
        if self.unit:
            systemctl("start", self.unit, timeout=160)
        else:
            if self.server == "dj2":
                limit = admin_maintenance.settings()["start_timeout_seconds"]
                interval = 2
            container = original.generation.split("/", 1)[0]
            admin_backups.docker("start", container)

        def ready():
            if not self.snapshot().running:
                return False
            endpoint, token = admin_maintenance.game_credential(
                self.config, self.server
            )
            if is_horizon(endpoint):
                horizon_console.metrics(endpoint, token)
            else:
                player_roster(endpoint, token, command)
            return True

        wait_until(ready, limit, interval=interval)
        if self.unit:
            systemctl("enable", self.unit)
        if self.gates:
            systemctl("enable", "--now", self.gates[0])


def wait_until(read, limit, *, interval=0.5):
    """Wait for a state observation without repeating a mutation."""
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        try:
            if read():
                return
        except RuntimeError, OSError, ValueError:
            pass
        time.sleep(interval)
    raise AdminError("Служба не подтвердила состояние. Проверьте статус.")


def _public_marker(server):
    path = os.environ.get("OMK_PUBLIC_SERVER_STATE_DIR")
    if not path:
        return None
    marker = stopped_marker(Path(path), server)
    if not os.access(marker.parent, os.W_OK):
        raise AdminError("Каталог состояния сервера недоступен для записи.")
    return marker


def _publish_stopped(marker, stopped):
    if marker is None:
        return
    if not stopped:
        marker.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(
        dir=marker.parent, prefix=".omk-power-", delete=False
    ) as file:
        pending = Path(file.name)
        try:
            file.write(b"stopped\n")
            file.flush()
            pending.chmod(0o644)
            os.fsync(file.fileno())
        except BaseException:
            file.close()
            pending.unlink(missing_ok=True)
            raise
    try:
        pending.replace(marker)
    finally:
        pending.unlink(missing_ok=True)


def change(config, server, action, *, progress=lambda _phase: None):
    """Run a confirmed start or backup-then-stop under the owner operation lock."""
    if action not in ACTIONS:
        raise ValueError("Unknown power action")
    with admin_backups.locked(config):
        operations_clear(config, server)
        runtime = ManagedPower(config, server)
        original = runtime.snapshot()
        marker = _public_marker(server)
        start = action == "server-start"
        if original.running == start:
            _publish_stopped(marker, not start)
            return "Сервер уже работает." if start else "Сервер уже выключен."
        if start:
            progress("starting")
            runtime.start(original)
            _publish_stopped(marker, False)
            return "Сервер запущен."
        progress("backup")
        try:
            archive = runtime.backup(original, progress)
        except (
            RuntimeError,
            OSError,
            ValueError,
            KeyError,
            EOFError,
            zipfile.BadZipFile,
        ):
            raise BackupFailed(
                "Копия не создана. Сервер продолжает работать."
            ) from None
        if not archive:
            raise BackupFailed("Копия не создана. Сервер продолжает работать.")
        if runtime.snapshot() != original:
            raise AdminError("Состояние сервера изменилось во время копирования.")
        progress("stopping")
        runtime.stop(original)
        _publish_stopped(marker, True)
        return "Резервная копия проверена. Сервер выключен."
