"""Reset one dimension of a managed Pumpkin world from a verified cold backup."""

import json
import os
import re
import shutil
import stat
import time
import tomllib

from omk.backups.backup_archive import regular_file
from omk.backups.cold_backup_worker import digest
from omk.deployment.ingress import operations_clear
from omk.labs.recovery.recovery_console import ConsoleError
from omk.owner import pumpkin_backup
from omk.owner.admin import AdminError
from omk.owner.admin_maintenance import game_credential
from omk.owner.game_adapter import player_roster
from omk.owner.operation_windows import record_window
from omk.shared.fs import regular, resolved

MODE = "pumpkin-dimension"
DIMENSIONS = {
    0: ("overworld", "Верхний мир"),
    -1: ("the_nether", "Нижний мир"),
    1: ("the_end", "Край"),
}
DESCRIPTION = "Чанки выбранного измерения сгенерируются заново с тем же сидом."


def _directory(path):
    if resolved(path) != path:
        raise AdminError("Pumpkin dimension directory is linked")
    if not path.is_dir():
        return None
    info = path.stat()
    return info.st_dev, info.st_ino


def _world(root):
    settings = root / "pumpkin.toml"
    if not regular(settings, root) or regular_file(settings) > 1024**2:
        raise AdminError("Pumpkin settings are unavailable")
    with settings.open("rb") as stream:
        name = tomllib.load(stream).get("default_level_name")
    if name != "world" or not _directory(root / "world"):
        raise AdminError("Pumpkin reset requires the managed world layout")
    return root / "world"


def _read_utilities(path, root):
    if not regular(path, root) or regular_file(path) > 16 * 1024**2:
        raise AdminError("Pumpkin utilities state is unavailable")
    return json.loads(path.read_bytes())


def _rewritten_utilities(root, worlds):
    folder = root / pumpkin_backup.DATA
    homes_path, claims_path = folder / "homes.json", folder / "claims.json"
    if homes_path.exists() or homes_path.is_symlink():
        homes = _read_utilities(homes_path, root)
        if not isinstance(homes, dict):
            raise AdminError("Invalid Pumpkin homes inventory")
        filtered = {
            player: {
                name: location
                for name, location in entries.items()
                if location["world"] not in worlds
            }
            for player, entries in homes.items()
        }
        filtered = {player: entries for player, entries in filtered.items() if entries}
        if filtered != homes:
            yield homes_path, filtered
    if claims_path.exists() or claims_path.is_symlink():
        claims = _read_utilities(claims_path, root)
        if not isinstance(claims, list):
            raise AdminError("Invalid Pumpkin claims inventory")
        filtered = [entry for entry in claims if entry[0][0] not in worlds]
        if filtered != claims:
            yield claims_path, filtered


def _sync(directory):
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write(path, data, original=None):
    with path.open("x", encoding="utf-8") as stream:
        if original is not None:
            os.fchown(stream.fileno(), original.st_uid, original.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(original.st_mode))
        json.dump(data, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())


def _install(root, pending, target, name, snapshot, verify_stopped):
    # Validate all planned edits before moving any live data.
    worlds = {name, f"minecraft:{name}"}
    if name == "overworld":
        worlds.add("world")
    rewrites = list(_rewritten_utilities(root, worlds))
    pending.mkdir(mode=0o700)
    moving = pending / "moving"
    moved = []
    try:
        _write(
            pending / "receipt.json", {"dimension": name, "backup_snapshot": snapshot}
        )
        for path, data in rewrites:
            _write(pending / f"new-{path.name}", data, path.stat())
        _sync(pending)
        _sync(root)
        verify_stopped()
        moving.touch(exist_ok=False)
        _sync(pending)
        for path in (target, *(path for path, _ in rewrites)):
            original = pending / path.name
            path.rename(original)
            moved.append((path, original))
            if path != target:
                (pending / f"new-{path.name}").rename(path)
            _sync(path.parent)
            _sync(pending)
        moving.unlink()
        _sync(pending)
    except AdminError, OSError, ValueError:
        if moved:
            verify_stopped()
            for path, original in reversed(moved):
                original.replace(path)
                _sync(path.parent)
        shutil.rmtree(pending)
        _sync(root)
        raise


def _ready(config, server, service, root, target, old_invocation):
    endpoint, secret = game_credential(config, server)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            if pumpkin_backup.active_invocation(
                service, root
            ) != old_invocation and _directory(target / "region"):
                player_roster(endpoint, secret, None)
                return
        except AdminError, ConsoleError:
            pass
        time.sleep(0.5)
    raise AdminError("Pumpkin did not confirm the regenerated dimension after restart")


def _reset(config, server, root, target, name, binding, invocation, result, announce):
    service = f"omk-pumpkin@{server}.service"
    operations_clear(config, server)
    endpoint, secret = game_credential(config, server)
    try:
        player_roster(endpoint, secret, None)
    except ConsoleError as error:
        raise AdminError("Pumpkin management is not ready for a reset") from error
    # A rollback that cannot be verified must leave the service stopped and
    # preserve the originals alongside the backup reference for inspection.
    pending = root / pumpkin_backup.RESET_STAGING
    result.update(stage="review", confirmation=None, effect="unknown")
    announce("stopping")
    with pumpkin_backup.stopped(
        service, root, invocation, resume=lambda: not (pending / "moving").exists()
    ) as verify_stopped:
        if _directory(target) != binding or target.stat().st_dev != root.stat().st_dev:
            raise AdminError("Pumpkin dimension changed during shutdown")
        announce("backup")
        archive = pumpkin_backup.create_stopped(config, server, verify_stopped)
        snapshot = archive.get("id", "")
        if archive.get("verified") is not True or not re.fullmatch(
            r"snapshot-[0-9a-f]{32}", snapshot
        ):
            raise AdminError("Pumpkin backup was not verified")
        result["backup_snapshot"] = snapshot
        announce("installing")
        _install(root, pending, target, name, snapshot, verify_stopped)
        announce("starting")
    _ready(config, server, service, root, target, invocation)
    shutil.rmtree(pending)
    _sync(root)
    result.update(stage="complete", effect="applied", ok=True)


def run(config, server, action, confirmation, catalog, dimension, progress, result):
    """Fill an owner receipt for an installed Vanilla-format Pumpkin world."""
    result["mode"] = MODE
    result["worlds"] = []
    root = config.servers[server]
    dimensions = _world(root) / "dimensions" / "minecraft"
    pending = root / pumpkin_backup.RESET_STAGING
    needs_review = pending.exists() or pending.is_symlink()
    candidates = {
        number: binding
        for number, (name, _) in DIMENSIONS.items()
        if (binding := _directory(dimensions / name)) is not None
    }
    if catalog:
        result["worlds"] = [
            {"dimension": number, "name": label, "description": DESCRIPTION}
            for number, (_, label) in DIMENSIONS.items()
            if number in candidates or needs_review
        ]
    dimension = next(iter(candidates), 0) if dimension is None else dimension
    result.update(dimension=dimension, stage="unsupported")
    if needs_review:
        result.update(
            stage="review",
            diagnostic="An unfinished Pumpkin dimension reset needs operator review",
        )
    elif dimension in candidates:
        name, label = DIMENSIONS[dimension]
        service = f"omk-pumpkin@{server}.service"
        invocation = pumpkin_backup.active_invocation(service, root)
        binding = candidates[dimension]
        token = digest([MODE, server, str(root), name, binding, invocation])
        result.update(stage="prepare", confirmation=token)
        if action == "run" and catalog and confirmation == token:
            started = time.time()
            try:
                _reset(
                    config,
                    server,
                    root,
                    dimensions / name,
                    name,
                    binding,
                    invocation,
                    result,
                    (lambda phase: progress(phase, label))
                    if progress
                    else lambda _: None,
                )
            finally:
                record_window(config, server, "world_reset", started, time.time())
            return result
    if action == "inspect" and (dimension in candidates or needs_review):
        result["ok"] = True
    else:
        result["error"] = "state_changed"
    return result
