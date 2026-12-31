"""Owner-only live world backup service and restricted offsite export."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import time
import zipfile
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath

from omk.backups.backup_archive import MAX_MANIFEST_BYTES, regular_file
from omk.backups.backup_store import BackupPolicy, BackupStore, _json_read, _lock
from omk.backups.stopped_world_backup import inventory
from omk.deployment import ingress
from omk.labs.recovery.recovery_console import ConsoleError, command, online_players
from omk.owner import (
    admin_backups as backups,
    admin_maintenance as maintenance,
)
from omk.owner.admin import AdminError, _read_json, _write_private, load_operator_config
from omk.owner.dj2_hybrid import HYBRID_MINUTES, HybridSlot
from omk.owner.dj2_save import DJ2_SAVE_COMMAND, DJ2_SAVE_TIMEOUT, confirm_dj2_save
from omk.owner.forge_backup_log import notify_forge
from omk.owner.hourly_backup_schedule import (
    HOUR,
    HYBRID_DAILY_HOUR,
    MOSCOW,
    daily_due,
    had_players,
    hour_end,
)
from omk.owner.operation_windows import read_windows, record_window
from omk.shared.fs import resolved

GIB = 1024**3
RETENTION = 6
POLICY = BackupPolicy(48 * GIB, RETENTION, 17 * GIB, 16 * GIB)
WORLD_MAX = 16 * GIB
OWNER_LOCK_WAIT = 10 * 60
OWNER_LOCK_POLL = 5
WORLD_RETRY_DELAYS = (5, 15, 30)
SNAPSHOT = r"snapshot-[a-f0-9]{32}"
SHA256 = r"[a-f0-9]{64}"
STAGES = {
    "checking": "Проверяем состояние сервера",
    "idle": "Пропущено — за прошедший час никто не играл",
    "duplicate": "Копия за этот час уже готова",
    "duplicate_half": "Копия за эти полчаса уже готова",
    "daily": "Ежедневный ZIP",
    "restic": "Полчасовая копия Restic",
    "both": "Ежедневный ZIP и полчасовая копия Restic",
    "offline": "Пропущено — Minecraft остановлен",
    "saving": "Сохраняем мир в Minecraft",
    "copying": "Копируем файлы мира",
    "verifying": "Проверяем содержимое архива",
    "retrying": "Файлы мира изменились, ждём перед новой попыткой",
    "publishing": "Сохраняем проверенный архив",
    "complete": "Копия на VPS готова",
    "failed": "Сбой при резервном копировании",
}
TRANSFER = {
    "copying": "Передача на Windows",
    "complete": "Копия на Windows проверена",
    "failed": "Сбой при передаче на Windows",
}
WINDOWS_ROOT = PureWindowsPath(r"F:\omkalitycraft_backup")
WINDOWS_MIRROR = WINDOWS_ROOT / "dj2" / "half-hourly"


class WorldChanged(ValueError):
    """The live source changed while its private snapshot was being captured."""


def _stamp():
    return datetime.now(UTC).isoformat(timespec="seconds")


def _path(config, server):
    if server not in config.servers:
        raise AdminError("Unknown backup server")
    return config.private / "hourly-backups" / server


def _read(config, path):
    return _read_json(path, config.private) if path.exists() else {}


def _write(config, path, stage, **details):
    _write_private(path, config.private, {"stage": stage, "time": _stamp(), **details})


def capture_windows(config, server):
    """Read the retained save-and-copy intervals as Unix seconds."""
    return read_windows(config, server, "hourly_backup")


def _store(folder, *, create=False):
    root = folder / "store"
    options = {"path_policy": "linux-server", "max_expanded_bytes": WORLD_MAX}
    if create and not root.exists():
        return BackupStore.create(root, POLICY, **options)
    return BackupStore(root, POLICY, **options)


def _world_path(target):
    rows = json.loads(backups.docker("volume", "inspect", target["data_volume"]))
    mount = Path(rows[0]["Mountpoint"])
    if len(rows) != 1 or not mount.is_absolute() or resolved(mount) != mount:
        raise AdminError("Backup source mount is unavailable")
    return mount / target["world"]


@contextlib.contextmanager
def _snapshot_directory(folder: Path) -> Generator[Path]:
    snapshot = folder / "snapshot-input"
    if resolved(snapshot) != snapshot.absolute() or snapshot.is_junction():
        raise AdminError("Linked hourly backup staging directory")
    if snapshot.exists():
        if not snapshot.is_dir():
            raise AdminError("Invalid hourly backup staging directory")
        # The owner lock protects this reserved, unpublished staging path.
        shutil.rmtree(snapshot)
    snapshot.mkdir(mode=0o700)
    try:
        yield snapshot
    finally:
        shutil.rmtree(snapshot)


def _copy_snapshot_file(source: Path, destination: Path, record: dict) -> None:
    remaining = record["bytes"]
    if regular_file(source) != remaining:
        raise WorldChanged("World file size changed during snapshot capture")
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with source.open("rb") as incoming, destination.open("xb") as outgoing:
        while remaining:
            block = incoming.read(min(remaining, 1024**2))
            if not block:
                raise WorldChanged("World file shrank during snapshot capture")
            outgoing.write(block)
            digest.update(block)
            remaining -= len(block)
        if incoming.read(1) or digest.hexdigest() != record["sha256"]:
            raise WorldChanged("World file changed during snapshot capture")


def _capture_snapshot(world, snapshot, read_input=inventory):
    options = {
        "world_name": world.name,
        "max_expanded_bytes": WORLD_MAX,
        "path_policy": "linux-server",
    }
    try:
        files = read_input(world, **options)
        size = sum(row["bytes"] for row in files.values())
        required = size + 2 * MAX_MANIFEST_BYTES + len(files) * 2048
        # Leave room for one ZIP next to the stable source. BackupStore checks
        # its additional space before publishing, even if Restic still needs it.
        if required > POLICY.staging_bytes or (
            shutil.disk_usage(snapshot).free < 2 * required + POLICY.reserve_bytes
        ):
            raise OSError("Недостаточно свободного места для копии")
        for name, record in files.items():
            _copy_snapshot_file(world.parent / name, snapshot / name, record)
        if read_input(world, **options) != files:
            raise WorldChanged("World changed during snapshot capture")
        return files
    except FileNotFoundError as error:
        raise WorldChanged("World file disappeared during snapshot capture") from error


def _compress(snapshot, pending, files):
    with pending.open("xb") as output:
        pending.chmod(0o600)
        with zipfile.ZipFile(
            output, "w", zipfile.ZIP_DEFLATED, compresslevel=1
        ) as archive:
            for name in sorted(files):
                archive.write(snapshot / name, name)
        output.flush()
        os.fsync(output.fileno())


@contextlib.contextmanager
def _pending_zip(folder: Path) -> Generator[Path]:
    pending = folder / "incoming.zip"
    # Only this reserved, unpublished path can be left by an interrupted job.
    if pending.exists() or pending.is_symlink():
        regular_file(pending)
        pending.unlink()
    try:
        yield pending
    finally:
        pending.unlink(missing_ok=True)


def _package(world, folder, stage, verify_source, *, read_input=inventory, plan=None):
    def publish_zip(pending):
        stage("verifying")
        verify_source()
        stage("publishing")
        return _store(folder, create=True).publish(pending, files)

    def daily_zip():
        with _pending_zip(folder) as pending:
            _compress(snapshot, pending, files)
            return publish_zip(pending)

    stage("copying")
    with contextlib.ExitStack() as stack:
        with _snapshot_directory(folder) as snapshot:
            files = _capture_snapshot(world, snapshot, read_input)
            verify_source()
            if plan is not None:
                return plan.publish(snapshot, files, stage, verify_source, daily_zip)
            pending = stack.enter_context(_pending_zip(folder))
            _compress(snapshot, pending, files)
        # Release the source before legacy ZIP-only publication.
        return publish_zip(pending)


def _capture(send, world, folder, stage, verify_source, *, plan=None):
    stage("saving")
    try:
        reply = send(DJ2_SAVE_COMMAND)
    except ConsoleError, OSError:
        print("DJ2 backup save: RCON exchange failed", file=sys.stderr)
        raise
    try:
        confirm_dj2_save(reply)
    except ConsoleError:
        print("DJ2 backup save: DJ2Fix receipt invalid", file=sys.stderr)
        raise
    return copy_stable(world, folder, stage, verify_source, plan=plan)


def copy_stable(
    world, folder, stage, verify_source, *, plan=None, read_input=inventory
):
    """Retry unstable reads without resending the save command."""
    # Only the unpublished file capture can be retried, never the game command.
    for delay in (*WORLD_RETRY_DELAYS, None):
        try:
            return _package(
                world, folder, stage, verify_source, plan=plan, read_input=read_input
            )
        except WorldChanged:
            if delay is None:
                raise
            stage("retrying")
            time.sleep(delay)
            verify_source()


def _scheduled_reason(when, latest, target, send):
    boundary = hour_end(when)
    if latest.get("slot") == boundary.isoformat():
        return "duplicate"
    if daily_due(when, latest):
        return "daily"
    online = online_players(send("list uuids")).values()
    log = backups.docker(
        "logs",
        "--timestamps",
        "--since",
        (boundary - HOUR).isoformat(),
        "--until",
        datetime.now(UTC).isoformat(),
        target["container"],
    )
    return "activity" if had_players(boundary, log, online) else "idle"


@contextlib.contextmanager
def _wait_for_owner_lock(config) -> Generator[None]:
    """Wait only for admission, before any attempt to save or publish."""
    deadline = time.monotonic() + OWNER_LOCK_WAIT
    with contextlib.ExitStack() as stack:
        while True:
            try:
                stack.enter_context(backups.locked(config))
            except backups.OwnerBusy:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(OWNER_LOCK_POLL, remaining))
            else:
                break
        yield


def _source(config, server):
    ingress.operations_clear(config, server)
    backups.local_engine()
    target = backups.target_for(config, server)
    binding = maintenance.binding(config, server)
    identity = maintenance.snapshot(target, binding)
    if not identity["running"]:
        return None

    def verify_source():
        if maintenance.snapshot(target, binding) != identity:
            raise AdminError("Minecraft перезапущен во время копирования")

    return target, verify_source


def _reason(plan, manual, now, config, last, target, send):
    if plan is not None:
        return "hybrid" if plan.reserve() else "duplicate_half"
    if manual:
        return "manual"
    return _scheduled_reason(now, _read(config, last), target, send)


def run(config, server, *, manual=False, hybrid=False):
    """Run the scheduled policy or create one explicitly requested snapshot."""
    if hybrid and (server != "dj2" or manual):
        raise AdminError("Hybrid backups require a scheduled DJ2 operation")
    folder = _path(config, server)
    status = folder / "run.json"
    last = folder / "latest.json"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    checkpoint = "checking"
    send = None
    announced = False

    def stage(value):
        nonlocal checkpoint
        checkpoint = value
        _write(config, status, value, hybrid=hybrid)

    try:
        with _wait_for_owner_lock(config):
            stage("checking")
            source = _source(config, server)
            if source is None:
                stage("offline")
                return
            target, verify_source = source
            now = datetime.now(UTC)
            plan = HybridSlot(config, folder, now) if hybrid else None
            endpoint, password = maintenance.credential(config, server)

            def send(text):
                return command(
                    endpoint,
                    password,
                    text,
                    timeout=DJ2_SAVE_TIMEOUT if text == DJ2_SAVE_COMMAND else 8,
                )

            reason = _reason(plan, manual, now, config, last, target, send)
            if reason in ("idle", "duplicate", "duplicate_half"):
                stage(reason)
                return
            world = _world_path(target)
            notify_forge(send, "started", world.parent)
            announced = True

            started = time.time()
            try:
                result = _capture(send, world, folder, stage, verify_source, plan=plan)
            finally:
                record_window(config, server, "hourly_backup", started, time.time())
            if not hybrid:
                _write(
                    config,
                    last,
                    "complete",
                    snapshot=result["id"],
                    slot=hour_end(now).isoformat(),
                    reason=reason,
                )
            stage("complete")
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        if not isinstance(error, backups.OwnerBusy):
            _write(config, status, "failed", step=checkpoint)
        if announced:
            notify_forge(send, "failed", world.parent)
        print(
            f"Hourly world backup failed during {checkpoint} ({type(error).__name__})",
            file=sys.stderr,
        )
        return False
    if announced:
        notify_forge(send, "complete", world.parent)
    return result if manual else True


def _exports(folder):
    root = folder / "store"
    if not root.exists():
        return []
    store = _store(folder)
    result = []
    with _lock(store.root, read_only=True):
        for entry in store.root.iterdir():
            if not re.fullmatch(SNAPSHOT, entry.name) or entry.is_symlink():
                continue
            marker = entry / "manifest.json"
            manifest = _json_read(marker)
            size = regular_file(entry / "archive.zip")
            if manifest["bytes"] != size or not re.fullmatch(
                SHA256, manifest["sha256"]
            ):
                raise ValueError("Invalid hourly backup manifest")
            result.append(
                {
                    "snapshot": entry.name,
                    "time": datetime.fromtimestamp(
                        marker.stat().st_mtime, UTC
                    ).isoformat(timespec="seconds"),
                    "sequence": manifest["sequence"],
                    "bytes": size,
                    "sha256": manifest["sha256"],
                }
            )
    return sorted(result, key=lambda row: row["sequence"])


def export_profiles(config, server, request, output):
    """Expose additional profiles only through the explicitly enabled SSH action."""
    if server != "dj2":
        raise ValueError("Invalid export entry point")
    if request.startswith("profile "):
        _, profile, request = request.split(" ", 2)
        if profile == "pumpkin":
            folder = _path(config, profile)
            if request == "restic-head" and _awaiting_first_snapshot(config, folder):
                output.write(b"pending\n")
                return
            _export(config, profile, request, output)
            return
        if profile not in ("cte2", "horizon"):
            raise ValueError("Invalid export profile")
        from omk.owner import native_daily  # noqa: PLC0415

        _export(config, profile, request, output, native=native_daily)
        return
    export(config, server, request, output)


def _awaiting_first_snapshot(config, folder):
    """Only a provisioned, empty Pumpkin repository may report a pending mirror."""
    if any((folder / name).exists() for name in ("hybrid.json", "restic-latest.json")):
        return False
    ledger = _read_json(folder / "restic/ledger.json", config.private)
    return (
        ledger.get("profile") == "pumpkin"
        and ledger["sequence"] == 0
        and ledger["kept"] == []
        and ledger["pending"] is None
        and not (folder / "restic/mirror.json").exists()
    )


def export(config, server, request, output):
    """Expose verified ZIPs and the restricted DJ2 mirror to the sync key."""
    if server != "dj2" and request.startswith("restic-"):
        raise ValueError("This entry point only exports the DJ2 mirror")
    _export(config, server, request, output)


def _export(config, server, request, output, *, native=None):
    folder = _path(config, server)

    def listing():
        if native is None:
            return _exports(folder)
        return native.listing(config, server, folder)

    if request.startswith("restic-"):
        from omk.backups.dj2_mirror import export as mirror_export  # noqa: PLC0415

        mirror_export(_path(config, server) / "restic", request, output)
        return
    verb, _, argument = request.partition(" ")
    if request == "list":
        output.write((json.dumps(listing()) + "\n").encode())
        return
    snapshot, _, digest = argument.partition(" ")
    if verb not in {"get", *TRANSFER} or not re.fullmatch(SNAPSHOT, snapshot):
        raise ValueError("Unsupported backup sync request")
    rows = {row["snapshot"]: row for row in listing()}
    if snapshot not in rows:
        raise ValueError("Snapshot is no longer retained")
    if verb == "get" and not digest:
        if native is not None:
            native.download(config, server, folder, snapshot, output)
            return
        with (folder / "store" / snapshot / "archive.zip").open("rb") as stream:
            shutil.copyfileobj(stream, output, length=1024**2)
    elif verb in TRANSFER and digest == rows[snapshot]["sha256"]:
        _write(config, folder / "transfer.json", verb, snapshot=snapshot)
        if verb == "complete":
            _write(config, folder / "received.json", verb, snapshot=snapshot)
    else:
        raise ValueError("Invalid backup transfer receipt")


def _moscow(value):
    return (
        datetime.fromisoformat(value).astimezone(MOSCOW).strftime("%d.%m.%Y %H:%M МСК")
    )


def _hybrid_overview(config, folder):
    last = _read(config, folder / "restic-latest.json")
    received = _read(config, folder / "restic" / "mirror-received.json")
    lines = []
    if last:
        lines += [
            "Restic на VPS · " + _moscow(last["time"]),
            f"Снимков на VPS — {last['count']} из {last.get('keep', 13)} · последний {last['snapshot'][:12]}",
        ]
        if capacity := last.get("capacity"):
            used = capacity["repository_bytes"]
            budget = capacity["budget_bytes"]
            lines += [
                f"Restic занимает {used / GIB:.2f} ГиБ · ориентир {budget / GIB:.2f} ГиБ",
                f"Свободно при записи — {capacity['free_bytes'] / GIB:.1f} ГиБ",
            ]
            if used > budget:
                lines.append("Расход выше ориентира. История может сократиться.")
        if not last.get("mirror_ready", False):
            lines.append("Не удалось подготовить зеркало Restic для Windows")
    else:
        lines.append("На VPS ещё нет подтверждённой копии Restic")
    if received and received.get("stage") == "complete":
        lines.append(
            "Последняя передача Restic на Windows · "
            + _moscow(received["time"])
            + " · "
            + received["snapshot"][:12]
        )
        if last and received["snapshot"] != last["snapshot"]:
            lines.append("Последний снимок Restic ещё не подтверждён на Windows")
    else:
        lines.append("Передача Restic на Windows ещё не подтверждена")
    return [*lines, ""]


def _schedule(server, hybrid):
    if not hybrid:
        return ["После каждого часа с игроками. Ежедневная копия к 04:00 МСК."]
    minute = HYBRID_MINUTES[server]
    return [
        f"VPS · Restic каждые 30 минут · :{minute:02} и :{minute + 30:02}",
        "Ежедневный ZIP создаёт сама игра."
        if server == "cte2"
        else f"Ежедневный ZIP к {HYBRID_DAILY_HOUR:02}:{minute:02} МСК.",
        "Синхронизация Windows · :04 и :34 каждого часа",
    ]


def overview(config, server):
    """Show current, last successful server and last verified local backup state."""
    folder = _path(config, server)
    if not folder.is_dir():
        return "Почасовые копии для этого сервера ещё не настроены."
    status = _read(config, folder / "run.json")
    latest = _read(config, folder / "latest.json")
    transfer = _read(config, folder / "transfer.json")
    received = _read(config, folder / "received.json")
    hybrid = (
        (folder / "hybrid.json").is_file()
        or status.get("hybrid", False)
        or (server in HYBRID_MINUTES and server != "dj2" and bool(status))
    )
    native = server in ("cte2", "horizon") and hybrid
    lines = ["Резервные копии мира", *_schedule(server, hybrid), ""]
    if status:
        stage = STAGES[status["stage"]]
        if status["stage"] == "failed":
            stage += " · " + STAGES[status["step"]]
        lines.append(_moscow(status["time"]) + "  " + stage)
    if hybrid:
        lines += _hybrid_overview(config, folder)
        lines.append("Архивы ZIP")
    if native:
        catalog = _read(config, folder / "native-daily.json")
        lines.append(f"Штатных ZIP проверено — {len(catalog.get('files', {}))}")
        if server == "horizon" and latest:
            lines.append("Последний ZIP по расписанию · " + _moscow(latest["time"]))
        if catalog.get("rejected"):
            lines.append(f"Не прошли проверку — {catalog['rejected']}")
    elif latest:
        kind = {
            "daily": "Ежедневная",
            "activity": "После игровой активности",
            "manual": "Ручная",
        }
        lines += [
            "Последняя копия на VPS · " + _moscow(latest["time"]),
            *([kind[latest["reason"]]] if latest.get("reason") in kind else []),
            str(folder / "store" / latest["snapshot"] / "archive.zip"),
        ]
    lines.append("")
    if transfer:
        lines.append(_moscow(transfer["time"]) + "  " + TRANSFER[transfer["stage"]])
    destination = WINDOWS_MIRROR if hybrid else WINDOWS_ROOT / server / "hourly"
    if hybrid and server != "dj2":
        destination /= server
    if received:
        lines += [
            "Последний подтверждённый ZIP на Windows · " + _moscow(received["time"]),
            str(destination / received["snapshot"] / "archive.zip"),
        ]
    else:
        lines += [
            "Ожидаем первый ZIP на Windows"
            if hybrid
            else "Ожидаем первую почасовую копию на Windows",
            str(destination),
        ]
    return "\n".join(lines)


def main():
    """Serve the hourly systemd unit or one request from the forced SSH command."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument(
        "action",
        choices=("run", "hybrid", "export", "export-profiles", "attest-native"),
    )
    args = parser.parse_args()
    config = load_operator_config(args.config)
    if args.action == "attest-native":
        from omk.owner.panels.owner_backups import attest_native  # noqa: PLC0415

        failures = attest_native(config, args.server)
        if failures:
            print(
                f"Native archives with failed verification: {failures}", file=sys.stderr
            )
        return int(bool(failures))
    if args.action == "hybrid" and args.server in ("cte2", "horizon", "pumpkin"):
        from omk.owner import native_hybrid  # noqa: PLC0415

        return int(not native_hybrid.run(config, args.server))
    if args.action in {"run", "hybrid"}:
        return int(run(config, args.server, hybrid=args.action == "hybrid") is False)
    raw = sys.stdin.readline(192)
    if not raw.endswith("\n") or sys.stdin.read(1):
        return 2
    try:
        send = export_profiles if args.action == "export-profiles" else export
        send(config, args.server, raw.removesuffix("\n"), sys.stdout.buffer)
    except ValueError, RuntimeError, OSError, KeyError:
        print("Backup sync request could not be completed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
