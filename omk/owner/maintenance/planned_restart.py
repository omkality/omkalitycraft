"""One explicitly authorized DJ2 restart. No scheduling or automatic retries."""

import hashlib
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep

from omk.backups.backup_store import read_snapshot_manifest
from omk.backups.ftb_backup_policy import ADAPTER
from omk.deployment.ingress import operations_clear
from omk.owner import admin_backups, admin_maintenance, hourly_backups
from omk.owner.admin import AdminError
from omk.owner.maintenance.maintenance_console import MaintenanceConsole
from omk.owner.server_power import ManagedPower, Snapshot

_WARNINGS = (300, 180, 60, 30, 10)
_GRACE = 5
_MAX_BACKUP_AGE = timedelta(minutes=15)


def _identity(path):
    stat = path.lstat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _check_backup(config, initial, report):
    if (
        not isinstance(report, dict)
        or report.get("verified") is not True
        or not isinstance(report.get("id"), str)
        or not re.fullmatch(hourly_backups.SNAPSHOT, report["id"])
        or type(report.get("sequence")) is not int
        or not isinstance(report.get("sha256"), str)
        or not re.fullmatch(hourly_backups.SHA256, report["sha256"])
    ):
        raise AdminError("Требуется проверенная ручная ZIP-копия DJ2.")
    root = hourly_backups._path(config, "dj2")
    latest = hourly_backups._read(config, root / "latest.json")
    if (
        latest.get("stage") != "complete"
        or latest.get("reason") != "manual"
        or latest.get("snapshot") != report["id"]
        or hourly_backups._read(config, root / "run.json").get("stage") != "complete"
        or not isinstance(latest.get("time"), str)
    ):
        raise AdminError("Нужна последняя копия текущего запуска DJ2.")
    saved = datetime.fromisoformat(latest["time"])
    started = datetime.fromisoformat(initial.generation.split("/", 1)[1])
    if (
        saved.tzinfo is None
        or started.tzinfo is None
        or saved < started
        or not timedelta(0) <= datetime.now(UTC) - saved <= _MAX_BACKUP_AGE
    ):
        raise AdminError("Перед отсчётом нужна свежая резервная копия DJ2.")
    folder = root / "store" / report["id"]
    if folder.resolve() != folder:
        raise AdminError("Проверьте каталог копии DJ2.")
    archive = folder / "archive.zip"
    meta = read_snapshot_manifest(archive, folder / "manifest.json")
    identity = _identity(archive)
    with archive.open("rb") as stream:
        if (
            meta["sequence"] != report["sequence"]
            or meta["sha256"] != report["sha256"]
            or hashlib.file_digest(stream, "sha256").hexdigest() != report["sha256"]
        ):
            raise AdminError("Архив DJ2 изменился после проверки.")
    # Use the unique archive ID as Core's per-boot replay fence.
    return report["id"].removeprefix("snapshot-"), archive, identity


def _same(runtime, expected):
    if runtime.snapshot() != expected:
        raise AdminError("Состояние контейнера DJ2 изменилось.")


def _console(config, runtime, expected, boot=None):
    if not expected.running or runtime.unit is not None:
        raise AdminError("Нужен работающий контейнер DJ2.")
    _same(runtime, expected)
    endpoint, secret = admin_maintenance.credential(config, "dj2")
    if endpoint.adapter != "omk-core112-rcon-v1":
        raise AdminError("Нужна консоль OmkalityCore для DJ2.")
    console = MaintenanceConsole(endpoint, secret)
    current = console.ready(ADAPTER, boot=boot)["boot"]
    console.no_operators(boot=current)
    _same(runtime, expected)
    return console, current


def ready(config, initial: Snapshot) -> str:
    """Check the running DJ2 container and Core policy without sending a notice."""
    with admin_backups.locked(config):
        operations_clear(config, "dj2")
        return _console(config, ManagedPower(config, "dj2"), initial)[1]


def _wait(due):
    while (remaining := due - monotonic()) > 0:
        sleep(remaining)
    if monotonic() - due > _GRACE:
        raise AdminError("Пропущен этап отсчёта. Сервер не остановлен.")


def _countdown(config, runtime, initial, operation, progress):
    boot = None
    deadline = None
    for seconds in _WARNINGS:
        if deadline is not None:
            _wait(deadline - seconds)
        console, boot = _console(config, runtime, initial, boot)
        if deadline is not None and monotonic() > deadline - seconds + _GRACE:
            raise AdminError("Готовность DJ2 не подтверждена вовремя.")
        receipt = console.warn(boot, operation, seconds)
        if receipt["replayed"]:
            raise AdminError("Отсчёт для этой копии уже запускался.")
        # Allow the entire advertised interval *after* the acknowledged delivery.
        deadline = monotonic() + seconds
        _same(runtime, initial)
        progress(f"notice-{seconds}-delivered-{receipt['delivered']}")
    _wait(deadline)
    return boot


def run_planned_restart(
    config,
    initial: Snapshot,
    *,
    backup: dict,
    close: Callable[[], bool],
    stop: Callable[[], bool],
    maintain: Callable[[], bool],
    start_and_verify: Callable[[], bool],
    reopen: Callable[[], bool],
    progress: Callable[[str], None] = print,
) -> Snapshot:
    """Warn DJ2 players, close admission, update and verify before reopening.

    Supply the freshly verified manual ZIP receipt and the matching live snapshot.
    Each callback must perform and verify one step and return exactly True.
    Close must keep the maintenance responder available through startup. Stop must
    wait for a clean exit. Start must check game readiness, not just power state.
    Failures propagate without retry, reopening, or automatic world restoration.
    """

    if not all(
        callable(func)
        for func in (close, stop, maintain, start_and_verify, reopen, progress)
    ):
        raise AdminError("Задайте все этапы перезапуска DJ2.")

    def step(name, perform):
        progress(name)
        if perform() is not True:
            raise AdminError(f"Этап {name} не подтверждён. Проверьте состояние DJ2.")

    with admin_backups.locked(config):
        operations_clear(config, "dj2")
        runtime = ManagedPower(config, "dj2")
        _same(runtime, initial)
        if not initial.running or runtime.unit is not None:
            raise AdminError("Нужен работающий контейнер DJ2.")
        operation, archive, identity = _check_backup(config, initial, backup)
        boot = _countdown(config, runtime, initial, operation, progress)
        operations_clear(config, "dj2")
        _console(config, runtime, initial, boot)
        if _identity(archive) != identity:
            raise AdminError("Во время отсчёта копия DJ2 изменилась.")
        step("close", close)
        _console(config, runtime, initial, boot)
        if _identity(archive) != identity:
            raise AdminError("Копия DJ2 изменилась во время закрытия входа.")
        step("stop", stop)
        stopped = Snapshot(False, initial.generation)
        _same(runtime, stopped)
        step("maintain", maintain)
        _same(runtime, stopped)
        step("start-and-verify", start_and_verify)
        started = runtime.snapshot()
        if (
            not started.running
            or started == initial
            or started.generation.split("/", 1)[0]
            != initial.generation.split("/", 1)[0]
        ):
            raise AdminError("Не подтверждён новый запуск прежнего контейнера DJ2.")
        operations_clear(config, "dj2")
        if _console(config, runtime, started)[1] == boot:
            raise AdminError("Не подтверждён новый запуск OmkalityCore.")
        step("reopen", reopen)
        return started
