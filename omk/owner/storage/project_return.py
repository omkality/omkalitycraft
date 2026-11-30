"""Owner journal for one selected full-release file return, never game lifecycle.

The controller supplies trusted snapshot selection and a Docker ownership fence,
holds the same operation lock and mounts both stopped sources read-only. Uncertain
writes are inspected, never repeated. No auth restore or boot/promotion permit.
"""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from uuid import uuid4

from omk.backups.backup_store import _directory, _sync_directory
from omk.game import project_policy as policy
from omk.owner import admin_backups as owner
from omk.owner.admin import AdminError, _private_path, _read_json, _write_private
from omk.owner.storage import (
    project_files,
    project_stage as raw,
)
from omk.shared.fs import regular, resolved

CANDIDATE_DIRECTORIES = project_files.CANDIDATE_DIRECTORIES
PHASES = {
    "planned",
    "raw-requested",
    "raw-staged",
    "policy-requested",
    "files-verified",
}
IMMUTABLE = {
    "schema",
    "operation",
    "server",
    "source",
    "target",
    "current",
    "raw",
    "adapter",
    "current_sha256",
    "fence_sha256",
    "created_at",
    "expires_at",
}


def path(config, operation):
    if not isinstance(operation, str) or not re.fullmatch(r"[a-f0-9]{32}", operation):
        raise AdminError("Invalid project return operation")
    return _private_path(config.private, "project-returns/" + operation + ".json")


def _now():
    return datetime.now(UTC)


def _current(current, world):
    _directory(current)
    policy.shared.ftb.check_runtime(current)
    data, _records, summary = policy.shared._current(current, world)
    if json.loads(data["ops.json"]):
        raise AdminError("Current project return authority must not contain operators")
    properties = policy.shared._read(current, "server.properties")
    policy.protected_properties(properties, properties, world)
    return raw._digest(summary)


def _fence(checkpoint):
    value = checkpoint()
    if not isinstance(value, dict) or len(json.dumps(value).encode()) > 65536:
        raise AdminError("Invalid project return ownership fence")
    # Docker callbacks must return whitelisted metadata, never Config.Env/Args.
    return raw._digest(value)


def _locations(config, source, target, current, *additional_roots):
    roots = (source, target, current, config.private, *additional_roots)
    for p in roots:
        _directory(p)
        if not p.is_absolute() or resolved(p) != p.absolute():
            raise AdminError("Project return requires explicit unlinked roots")
    if any(
        a.is_relative_to(b) or b.is_relative_to(a)
        for i, a in enumerate(roots)
        for b in roots[i + 1 :]
    ):
        raise AdminError("Project return sources, target and journal must be separate")


def _save(config, r, phase):
    r["phase"] = phase
    if len(json.dumps(r).encode()) > 65536:
        raise AdminError("Project return journal exceeds limit")
    _write_private(path(config, r["operation"]), config.private, r)
    _sync_directory(path(config, r["operation"]).parent)
    _sync_directory(config.private)


def read(config, operation):
    r = _read_json(path(config, operation), config.private)
    expected = IMMUTABLE | {"intent_sha256", "phase"}
    if (
        set(r) - expected - {"policy", "candidate"}
        or not expected <= set(r)
        or type(r["schema"]) is not int
        or r["schema"] != 1
        or r["operation"] != operation
        or r["server"] not in config.servers
        or r["phase"] not in PHASES
        or r["adapter"] != policy.ADAPTER
        or raw._digest({k: r[k] for k in IMMUTABLE}) != r["intent_sha256"]
        or ("policy" in r) != (r["phase"] in {"policy-requested", "files-verified"})
    ):
        raise AdminError("Invalid project return journal")
    if "candidate" in r:
        candidate = r["candidate"]
        if (
            r["phase"] != "files-verified"
            or not isinstance(candidate, dict)
            or set(candidate) != {"root", "fence_sha256", "stage"}
            or not isinstance(candidate["root"], str)
            or not (
                PurePosixPath(candidate["root"]).is_absolute()
                or Path(candidate["root"]).is_absolute()
            )
            or not isinstance(candidate["fence_sha256"], str)
            or not re.fullmatch(r"[a-f0-9]{64}", candidate["fence_sha256"])
            or candidate["stage"] not in ("copy-requested", "files-verified")
        ):
            raise AdminError("Invalid project return candidate record")
    return r


def status(config, operation):
    r = read(config, operation)
    result = {
        "operation": operation,
        "server": r["server"],
        "phase": r["phase"],
        "files_verified": r["phase"] == "files-verified",
        **policy.FLAGS,
        "current_policy_reconciled": r["phase"] == "files-verified",
    }
    if "candidate" in r:
        result["candidate_stage"] = r["candidate"]["stage"]
    return result


def plan(
    config,
    server,
    source,
    target,
    current,
    *,
    world,
    selection,
    settings,
    checkpoint,
    environment=None,
    operation=None,
    source_repository=None,
):
    """Persist independently selected identity before the first target write."""
    if server not in config.servers or config.servers[server] != current:
        raise AdminError("Current source must match the owner server allowlist")
    _locations(config, source, target, current)
    operation = uuid4().hex if operation is None else operation
    journal = path(config, operation)
    limits = owner.settings(environment)
    with owner.locked(config):
        folder = journal.parent
        if folder.exists() and (
            folder.is_symlink()
            or any(
                not p.is_file()
                or p.is_symlink()
                or not re.fullmatch(r"[a-f0-9]{32}\.json", p.name)
                for p in folder.iterdir()
            )
        ):
            raise AdminError("Project return journal contains foreign entries")
        if journal.exists() or (
            folder.exists() and len(list(folder.iterdir())) >= limits["journal_count"]
        ):
            raise AdminError(
                "Project return journal capacity or operation already used"
            )
        fence = _fence(checkpoint)
        current_hash = _current(current, world)
        expected = raw.plan(
            source,
            target,
            operation=operation,
            world=world,
            selection=selection,
            settings=settings,
            source_repository=source_repository,
        )
        if _fence(checkpoint) != fence or _current(current, world) != current_hash:
            raise AdminError("Project return source changed during planning")
        now = _now()
        r = {
            "schema": 1,
            "operation": operation,
            "server": server,
            "source": str(source),
            "target": str(target),
            "current": str(current),
            "raw": expected,
            "adapter": policy.ADAPTER,
            "current_sha256": current_hash,
            "fence_sha256": fence,
            "created_at": now.isoformat(),
            "expires_at": (
                now + timedelta(seconds=limits["plan_ttl_seconds"])
            ).isoformat(),
        }
        r["intent_sha256"] = raw._digest(r)
        _save(config, r, "planned")
    return status(config, operation)


def _stable(config, r, checkpoint, *, start=False):
    source, target, current = (Path(r[k]) for k in ("source", "target", "current"))
    _locations(config, source, target, current)
    if config.servers.get(r["server"]) != current:
        raise AdminError("Project return current source allowlist changed")
    if (
        _fence(checkpoint) != r["fence_sha256"]
        or _current(current, r["raw"]["world"]) != r["current_sha256"]
    ):
        raise AdminError("Project return ownership or current source changed")
    created, expires = (
        datetime.fromisoformat(r[k]) for k in ("created_at", "expires_at")
    )
    now = _now()
    if (
        created.utcoffset() != timedelta(0)
        or expires.utcoffset() != timedelta(0)
        or expires <= created
    ):
        raise AdminError("Invalid project return lifetime")
    if start and not created <= now <= expires:
        raise AdminError("Project return plan expired or clock moved backwards")
    raw._bound(source, target, r["raw"])
    return source, target, current


def run(config, operation, *, checkpoint):
    """Apply only a known unstarted phase; unknown writes require explicit verify."""
    with owner.locked(config):
        r = read(config, operation)
        if r["phase"] not in {"planned", "raw-staged"}:
            raise AdminError(
                "Project return write already requested; inspect with verify"
            )
        source, target, current = _stable(config, r, checkpoint, start=True)
        if r["phase"] == "planned":
            _save(config, r, "raw-requested")
            raw.stage(source, target, expected=r["raw"])
            _stable(config, r, checkpoint)
            _save(config, r, "raw-staged")
        r["policy"] = policy.plan(
            source, target, current, raw_expected=r["raw"], adapter=r["adapter"]
        )
        _stable(config, r, checkpoint, start=True)
        _save(config, r, "policy-requested")
        policy.stage(
            source, target, current, raw_expected=r["raw"], expected=r["policy"]
        )
        _stable(config, r, checkpoint)
        policy.verify(
            source, target, current, raw_expected=r["raw"], expected=r["policy"]
        )
        _save(config, r, "files-verified")
    return status(config, operation)


def verify(config, operation, *, checkpoint):
    """Inspect uncertain output without file apply; recovery may advance the journal."""
    with owner.locked(config):
        r = read(config, operation)
        if r["phase"] == "planned":
            raise AdminError("Project return has no requested write to verify")
        source, target, current = _stable(config, r, checkpoint)
        if r["phase"] in {"raw-requested", "raw-staged"}:
            raw.verify(source, target, expected=r["raw"])
            _stable(config, r, checkpoint)
            _save(config, r, "raw-staged")
        else:
            policy.verify(
                source, target, current, raw_expected=r["raw"], expected=r["policy"]
            )
            _stable(config, r, checkpoint)
            _save(config, r, "files-verified")
    return status(config, operation)


class _CandidateInput:
    def __init__(self, game):
        self.game = game

    def open(self, name):
        path = self.game / name
        if not regular(path, self.game) or path.stat().st_nlink != 1:
            raise AdminError("Unsafe staged file in project candidate copy")
        return path.open("rb")


def _candidate_inventory(config, r, candidate, checkpoint, *, start=False):
    if r["phase"] != "files-verified":
        raise AdminError("A candidate requires the verified project return")
    source, target, current = _stable(config, r, checkpoint, start=start)
    _locations(config, source, target, current, candidate)
    if candidate.stat().st_mode & 0o077:
        raise AdminError("Project candidate requires a private destination")
    if start:
        raw._empty(candidate)
    inventory = policy.verify_game_inventory(
        source, target, current, raw_expected=r["raw"], expected=r["policy"]
    )
    if {".omk", *CANDIDATE_DIRECTORIES}.intersection(inventory[0]):
        raise AdminError("Project candidate runtime directory conflicts with a file")
    return target / raw.GAME, inventory


def _candidate_fences(r, checkpoint, candidate_checkpoint):
    if (
        _fence(checkpoint) != r["fence_sha256"]
        or _fence(candidate_checkpoint) != r["candidate"]["fence_sha256"]
    ):
        raise AdminError("Project return or candidate ownership changed")


def _check_candidate_files(candidate, inventory, settings):
    runtime, modes, world = inventory
    project_files.check_game_files(
        candidate, runtime, modes, world, settings, required_dirs=CANDIDATE_DIRECTORIES
    )
    if any(
        (candidate / name).stat().st_mode & 0o777 != 0o700
        for name in CANDIDATE_DIRECTORIES
    ):
        raise AdminError("Project candidate runtime directories must be private")


def prepare_candidate(
    config, operation, candidate, *, checkpoint, candidate_checkpoint
):
    """Copy a verified return to a separate empty owned game volume, once.

    The caller supplies read-only fences for the return and exclusive destination.
    A successful copy permits inspection, with boot and admission handled separately.
    """
    with owner.locked(config):
        r = read(config, operation)
        if "candidate" in r:
            raise AdminError("Project candidate copy already requested; verify it")
        fence = _fence(candidate_checkpoint)
        game, inventory = _candidate_inventory(
            config, r, candidate, checkpoint, start=True
        )
        runtime, modes, world = inventory
        files = runtime | world
        settings = r["raw"]["settings"]
        raw._space(
            candidate,
            {
                "bytes": sum(entry["bytes"] for entry in files.values()),
                "files": len(files),
                "settings": settings,
            },
        )
        r["candidate"] = {
            "root": str(candidate),
            "fence_sha256": fence,
            "stage": "copy-requested",
        }
        _candidate_fences(r, checkpoint, candidate_checkpoint)
        raw._empty(candidate)
        _save(config, r, "files-verified")
        reader = _CandidateInput(game)
        for name, entry in files.items():
            raw.copy_file(reader, name, candidate, entry)
            if name in modes:
                with (candidate / name).open("rb") as file:
                    os.fchmod(file.fileno(), modes[name])
                    os.fsync(file.fileno())
        for name in CANDIDATE_DIRECTORIES:
            directory = candidate / name
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            directory.chmod(0o700)
            _sync_directory(directory)
            _sync_directory(directory.parent)
        _sync_directory(candidate)
        _check_candidate_files(candidate, inventory, settings)
        _candidate_fences(r, checkpoint, candidate_checkpoint)
        r["candidate"]["stage"] = "files-verified"
        _save(config, r, "files-verified")
    return status(config, operation)


def verify_candidate(config, operation, *, checkpoint, candidate_checkpoint):
    """Confirm the untouched candidate or reconcile a lost copy response."""
    with owner.locked(config):
        r = read(config, operation)
        if "candidate" not in r:
            raise AdminError("Project return has no requested candidate copy")
        _candidate_fences(r, checkpoint, candidate_checkpoint)
        candidate = Path(r["candidate"]["root"])
        _, inventory = _candidate_inventory(config, r, candidate, checkpoint)
        _check_candidate_files(candidate, inventory, r["raw"]["settings"])
        _candidate_fences(r, checkpoint, candidate_checkpoint)
        if r["candidate"]["stage"] == "copy-requested":
            r["candidate"]["stage"] = "files-verified"
            _save(config, r, "files-verified")
    return status(config, operation)
