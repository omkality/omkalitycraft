"""Turn a native Horizon backup into a verified, world-only owner download."""

import hashlib
import os
import shutil
import stat
import zipfile
from uuid import uuid4

from omk.backups.backup_archive import MAX_FILES, backup_path_parts
from omk.deployment.ingress import operations_clear
from omk.owner import admin_backups, horizon_console, hourly_backups
from omk.owner.admin_maintenance import game_credential
from omk.owner.backup_integrity import open_archive
from omk.shared.fs import regular, resolved


def _copy_archive(original, path, length):
    inventory = {}
    with open_archive(original, length) as source, path.open("xb") as target:
        path.chmod(0o600)
        with zipfile.ZipFile(source) as incoming:
            members = incoming.infolist()
            if len(members) > 2 * MAX_FILES or original.stat().st_size != length:
                raise ValueError("Invalid native Horizon backup inventory")
            world = [
                member
                for member in members
                if member.filename.startswith("world/") and not member.is_dir()
            ]
            if (
                len(world) > MAX_FILES
                or sum(member.file_size for member in world) > hourly_backups.WORLD_MAX
                or not any(
                    member.filename == "world/level.dat" and member.file_size
                    for member in world
                )
            ):
                raise ValueError("The native Horizon backup has no complete world")
            with zipfile.ZipFile(
                target, "w", zipfile.ZIP_DEFLATED, compresslevel=1
            ) as outgoing:
                for member in world:
                    name = member.filename
                    backup_path_parts(name, path_policy="linux-server")
                    kind = stat.S_IFMT(member.external_attr >> 16)
                    if (
                        member.orig_filename != name
                        or name in inventory
                        or kind not in {0, stat.S_IFREG}
                    ):
                        raise ValueError("Invalid native Horizon backup member")
                    digest = hashlib.sha256()
                    with (
                        incoming.open(member) as reader,
                        outgoing.open(name, "w", force_zip64=True) as writer,
                    ):
                        while block := reader.read(1024**2):
                            digest.update(block)
                            writer.write(block)
                    inventory[name] = {
                        "bytes": member.file_size,
                        "sha256": digest.hexdigest(),
                    }
        target.flush()
        os.fsync(target.fileno())
    return inventory


def create_locked(config, server, stage=lambda _phase: None):
    """Capture a live world and publish its verified copy while holding the owner lock."""
    folder = hourly_backups._path(config, server)
    if resolved(folder) != folder:
        raise ValueError("Invalid Horizon backup store")
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    root = config.servers[server]
    endpoint, token = game_credential(config, server)
    pending = folder / f".horizon-{uuid4().hex}.zip"
    stage("saving")
    archive = root / "backups" / horizon_console.backup(endpoint, token)
    if not regular(archive, root):
        raise ValueError("Missing or linked Horizon backup")
    size = archive.stat().st_size
    policy = hourly_backups.POLICY
    if (
        not 0 < size <= policy.staging_bytes
        or shutil.disk_usage(folder).free < 2 * size + policy.reserve_bytes
    ):
        raise ValueError("Insufficient space to publish a verified Horizon backup")
    try:
        # Horizon's native ZIP includes settings and lists. Export only world files.
        stage("copying")
        files = _copy_archive(archive, pending, size)
        stage("verifying")
        return hourly_backups._store(folder, create=True).publish(pending, files)
    finally:
        pending.unlink(missing_ok=True)


def create(config, server):
    """Save a Horizon archive for the common owner clients without stopping the game."""
    with admin_backups.locked(config):
        operations_clear(config, server)
        return create_locked(config, server)
