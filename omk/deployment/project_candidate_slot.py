"""Resolve a verified return and its separate volume for the owner slot lifecycle."""

import re

from omk.backups.cold_backup_worker import digest
from omk.owner import admin_backups as backups
from omk.owner.admin import AdminError
from omk.owner.panels import owner_volumes

VOLUME_LABEL = "omkality.project-return"


def _target(volume, operation):
    if not isinstance(volume, str) or not backups.RESOURCE.fullmatch(volume):
        raise AdminError("Invalid project candidate volume name")
    if not isinstance(operation, str) or not re.fullmatch(r"[a-f0-9]{32}", operation):
        raise AdminError("Invalid project return operation")
    return {"data_volume": volume, "owner": operation, "label": VOLUME_LABEL}


def volume_identity(volume, operation, *, allowed_container=None):
    """Fingerprint a volume labelled for this return and reject any foreign attachment."""
    return owner_volumes.destination(
        _target(volume, operation), unused=True, allowed_container=allowed_container
    )


def _reserved_volumes(config):
    _, entries = backups.read_targets(config)
    volumes = {
        entry[key]
        for entry in entries.values()
        for key in ("data_volume", "store_volume")
    }
    path = config.private / backups.NEXT_TARGET_FILE
    if path.exists() or path.is_symlink() or path.is_junction():
        _, pending = backups.read_targets(config, replacement=True)
        volumes.update(
            entry[key]
            for entry in pending.values()
            for key in ("data_volume", "store_volume")
        )
    for name in sorted(owner_volumes.FILES):
        path = config.private / name
        if path.exists() or path.is_symlink() or path.is_junction():
            for entry in owner_volumes.document(config, name).values():
                owner_volumes.validate_entry(entry, name)
                volumes.add(entry["data_volume"])
    return volumes


def record(config, selection):
    """Load immutable return data and verify the stopped authority bound at preparation."""
    from omk.owner.storage import project_return  # noqa: PLC0415

    target = _target(selection["volume"], selection["operation"])
    authority = project_return.read(config, selection["operation"])
    if (
        authority["phase"] != "files-verified"
        or authority.get("candidate", {}).get("stage") != "files-verified"
    ):
        raise AdminError("Project candidate launch requires a verified return copy")
    if target["data_volume"] in _reserved_volumes(config):
        raise AdminError(
            "Project candidate volume aliases an owner source, store or staging target"
        )
    backups.local_engine()
    server = authority["server"]
    source = backups.target_for(config, server)
    checkpoint = backups.checkpoint(source)
    raw = authority["raw"]
    if (
        digest(checkpoint) != authority["fence_sha256"]
        or raw["world"] != source["world"]
    ):
        raise AdminError(
            "Stopped project return authority changed or was not bound to the backup source"
        )
    return {
        "server": server,
        "source": source,
        "target": {
            **target,
            "image": raw["selection"]["release_identity"]["game_image_id"],
        },
        "checkpoint": checkpoint,
        "return_sha256": digest(authority),
        "destination_sha256": authority["candidate"]["fence_sha256"],
        "project_proof": {
            "world": raw["world"],
            "runtime_bytes": raw["settings"]["runtime_bytes"],
            "world_bytes": raw["settings"]["world_bytes"],
            "runtime_sha256": authority["policy"]["runtime_after_sha256"],
            "world_sha256": authority["policy"]["world_after_sha256"],
        },
    }


def stable(parent, *, allowed_container=None):
    """Require the same volume that was checked by the project return."""
    target = parent["target"]
    fingerprint = volume_identity(
        target["data_volume"], target["owner"], allowed_container=allowed_container
    )
    if digest(fingerprint) != parent["destination_sha256"]:
        raise AdminError("Project candidate volume differs from the verified return")
