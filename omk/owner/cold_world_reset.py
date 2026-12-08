"""Shared owner reset transaction for stopped Minecraft world directories."""

import json
import os
import re
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from omk.backups.cold_backup_worker import digest
from omk.deployment.ingress import operations_clear
from omk.owner.admin import AdminError
from omk.owner.operation_windows import record_window
from omk.shared.fs import resolved

STAGING = ".omk-dimension-reset"
FULL_DESCRIPTION = (
    "Будут сброшены все измерения, инвентари, достижения и игровой прогресс на сервере."
)
DIMENSION_DESCRIPTION = (
    "Сбросится выбранное измерение. Игроки из него при входе окажутся "
    "в безопасной точке Верхнего мира."
)


@dataclass(frozen=True)
class WorldResetTarget:
    """Bind the owner-facing selection to a logical dimension and its directory."""

    key: str
    label: str
    path: Path


def directory(path):
    if resolved(path) != path:
        raise AdminError("Папка измерения не должна быть ссылкой.")
    if not path.is_dir():
        return None
    info = path.stat()
    return info.st_dev, info.st_ino


def systemctl(*args, timeout=15):
    """Run the bounded local systemd operation without relaying private diagnostics."""
    try:
        call = subprocess.run(
            ("systemctl", "--system", *args),
            timeout=timeout,
            capture_output=True,
            text=True,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        raise AdminError("Не удалось выполнить операцию systemd.") from None
    return call.stdout


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write(path, payload, original=None):
    with path.open("xb") as stream:
        if original is not None:
            os.fchown(stream.fileno(), original.st_uid, original.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(original.st_mode))
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def _stage_world_config(source, candidate, retained):
    original = source.stat()
    candidate.mkdir(mode=stat.S_IMODE(original.st_mode))
    os.chown(candidate, original.st_uid, original.st_gid)
    candidate.chmod(stat.S_IMODE(original.st_mode))
    for name in retained:
        source_dir, target_dir = source / name, candidate / name
        shutil.copytree(source_dir, target_dir)
        folders = [target_dir]
        for path in (target_dir, *target_dir.rglob("*")):
            old = (source / path.relative_to(candidate)).stat()
            os.chown(path, old.st_uid, old.st_gid)
            if path.is_file():
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
            elif path != target_dir:
                folders.append(path)
        for folder in reversed(folders):
            sync_directory(folder)
    sync_directory(candidate)


def install(root, pending, target, snapshot, edits, verify_stopped, *, retained=()):
    """Move the original data aside and restore it if any staged change fails."""
    pending.mkdir(mode=0o700)
    moving = pending / "moving"
    moved = []
    try:
        receipt = {"dimension": target.key, "backup_snapshot": snapshot}
        _write(pending / "receipt.json", json.dumps(receipt).encode("utf-8"))
        for path, data in edits:
            _write(pending / f"new-{path.name}", data, path.stat())
        folders = [name for name in retained if directory(target.path / name)]
        if folders:
            _stage_world_config(
                target.path, pending / f"new-{target.path.name}", folders
            )
        sync_directory(pending)
        sync_directory(root)
        verify_stopped()
        moving.touch(exist_ok=False)
        sync_directory(pending)
        for path in (target.path, *(path for path, _ in edits)):
            original = pending / path.name
            replacement = pending / f"new-{path.name}"
            path.rename(original)
            moved.append((path, original, replacement))
            if replacement.exists():
                replacement.rename(path)
            sync_directory(path.parent)
            sync_directory(pending)
    except AdminError, OSError, ValueError:
        if moved:
            verify_stopped()
            for path, original, replacement in reversed(moved):
                if path.exists():
                    path.rename(replacement)
                original.rename(path)
                sync_directory(path.parent)
        shutil.rmtree(pending)
        sync_directory(root)
        raise
    moving.unlink()
    sync_directory(pending)


def _execute(config, server, adapter, target, binding, invocation, result, announce):
    root, pending = adapter.root, adapter.root / STAGING
    operations_clear(config, server)
    result.update(stage="review", confirmation=None, effect="unknown")
    announce("stopping")
    with adapter.stopped(
        invocation, target, resume=lambda: not (pending / "moving").exists()
    ) as verify_stopped:
        if (
            directory(target.path) != binding
            or target.path.stat().st_dev != root.stat().st_dev
        ):
            raise AdminError("Папка мира изменилась во время остановки сервера.")
        announce("backup")
        archive = adapter.backup(verify_stopped)
        snapshot = archive.get("id", "")
        if archive.get("verified") is not True or not re.fullmatch(
            r"snapshot-[0-9a-f]{32}", snapshot
        ):
            raise AdminError("Pumpkin or Forge backup was not verified")
        result["backup_snapshot"] = snapshot
        announce("installing")
        edits = list(adapter.edits(target, invocation))
        install(
            root,
            pending,
            target,
            snapshot,
            edits,
            verify_stopped,
            retained=adapter.retained if target.key == "minecraft:overworld" else (),
        )
        announce("starting")
    adapter.ready(target, invocation)
    shutil.rmtree(pending)
    sync_directory(root)
    result.update(stage="complete", effect="applied", ok=True)


def run(
    config, server, adapter, action, confirmation, catalog, dimension, progress, result
):
    """Serve the same confirmation, receipt and backup gate for both cold adapters."""
    result.update(mode=adapter.mode, worlds=[])
    pending = adapter.root / STAGING
    needs_review = pending.exists() or pending.is_symlink()
    targets = adapter.worlds()
    candidates = {
        index: binding
        for index, target in targets.items()
        if (binding := directory(target.path)) is not None
    }
    if catalog:
        result["worlds"] = [
            {
                "dimension": index,
                "name": target.label,
                "description": (
                    FULL_DESCRIPTION if index == 0 else DIMENSION_DESCRIPTION
                ),
            }
            for index, target in targets.items()
            if index in candidates or needs_review
        ]
    dimension = next(iter(candidates), 0) if dimension is None else dimension
    result.update(dimension=dimension, stage="unsupported")
    if needs_review:
        result.update(stage="review", diagnostic="Незавершённый вайп требует проверки.")
    elif dimension in candidates:
        target = targets[dimension]
        invocation = adapter.invocation()
        binding = candidates[dimension]
        token = digest(
            [
                "world-reset-v2",
                adapter.mode,
                server,
                str(target.path),
                binding,
                invocation,
            ]
        )
        result.update(stage="prepare", confirmation=token)
        if action == "run" and catalog and confirmation == token:
            started = time.time()
            try:
                _execute(
                    config,
                    server,
                    adapter,
                    target,
                    binding,
                    invocation,
                    result,
                    (lambda phase: progress(phase, target.label))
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
