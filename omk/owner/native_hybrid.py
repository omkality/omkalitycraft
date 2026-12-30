"""Half-hour capture for running CTE2 and Horizon servers and checked world-only downloads."""

import sys
import time
from datetime import UTC, datetime

from omk.deployment.ingress import operations_clear
from omk.labs.recovery.recovery_console import BACKUP_CHAT, command
from omk.owner import (
    admin_backups,
    game_adapter,
    horizon_console,
    hourly_backups as hb,
    native_daily,
)
from omk.owner.admin import AdminError
from omk.owner.admin_maintenance import game_credential
from omk.owner.cte2_reset import Forge120ResetAdapter
from omk.owner.dj2_hybrid import HybridSlot
from omk.owner.horizon_reset import HorizonResetAdapter, _world
from omk.owner.operation_windows import record_window
from omk.shared.fs import resolved

PROFILES = {"cte2": game_adapter.FORGE120, "horizon": horizon_console.ADAPTER}
ERRORS = (OSError, RuntimeError, ValueError, KeyError)


def _paths(config, server):
    if (
        server not in PROFILES
        or server not in config.game_consoles
        or config.game_consoles[server].adapter != PROFILES[server]
    ):
        raise AdminError("Unsupported native backup profile")
    folder = hb._path(config, server)
    world = config.servers[server] / "world"
    if (
        resolved(folder) != folder
        or resolved(world) != world
        or folder.is_relative_to(world)
        or world.is_relative_to(folder)
    ):
        raise AdminError("Invalid native backup paths")
    return folder, world


def _identity(config, server, world):
    # Only read the same runtime binding used for controlled maintenance.
    if server == "horizon":
        if _world(config.servers[server]) != world:
            raise AdminError("Unexpected Horizon world")
        return HorizonResetAdapter(config, server).invocation()
    admin_backups.local_engine()
    return Forge120ResetAdapter(config, server).invocation()


def _announce(endpoint, secret, state):
    try:
        if horizon_console.is_horizon(endpoint):
            horizon_console.backup_notice(endpoint, secret, state)
        else:
            command(endpoint, secret, BACKUP_CHAT[state], timeout=8)
    except ERRORS as error:
        print(f"Backup notice {state} failed ({type(error).__name__})", file=sys.stderr)


def _save(config, server, folder, world, stage):
    identity = _identity(config, server, world)
    endpoint, secret = game_credential(config, server)

    def verify():
        if _identity(config, server, world) != identity:
            raise AdminError("Server changed during native capture")

    plan = HybridSlot(config, folder, datetime.now(UTC), profile=server)
    if not plan.reserve():
        stage("duplicate_half")
        return
    stage("saving")
    started = time.time()
    _announce(endpoint, secret, "started")
    complete = False
    try:
        game_adapter.menu_action(endpoint, secret, "save", world.parent, command)
        verify()
        hb.copy_stable(world, folder, stage, verify, plan=plan)
        complete = True
    finally:
        _announce(endpoint, secret, "complete" if complete else "failed")
        record_window(config, server, "hourly_backup", started, time.time())


def run(config, server):
    """Make one confirmed Restic snapshot and independently refresh native ZIP exports."""
    folder, world = _paths(config, server)

    def stage(value):
        nonlocal phase
        phase = value
        hb._write(config, folder / "run.json", value)

    phase = "checking"
    with hb._wait_for_owner_lock(config):
        operations_clear(config, server)
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        stage("checking")
        failed = None
        try:
            _save(config, server, folder, world, stage)
        except ERRORS as error:
            failed = phase
            print(
                f"{server} backup failed during {phase} ({type(error).__name__})",
                file=sys.stderr,
            )
        try:
            managed = hb._exports(folder) if server == "horizon" else []
            if server == "cte2" or (
                len(managed) < hb.RETENTION
                and (config.servers[server] / "backups").is_dir()
            ):
                native_daily.sync(config, server, folder)
            if (
                not managed
                and server == "cte2"
                and not native_daily.exports(config, server, folder)
            ):
                raise AdminError("No verified native ZIPs")
        except ERRORS as error:
            failed = failed or "daily"
            print(
                f"{server} ZIP export unavailable ({type(error).__name__})",
                file=sys.stderr,
            )
        if failed:
            hb._write(config, folder / "run.json", "failed", step=failed)
            return False
        if phase != "duplicate_half":
            stage("complete")
        return True
