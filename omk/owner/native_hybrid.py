"""Schedule verified CTE2, Horizon and Pumpkin backups under the owner lock."""

import re
import sys
import time
from datetime import UTC, datetime

from omk.deployment.ingress import operations_clear
from omk.labs.recovery.recovery_console import command
from omk.owner import (
    admin_backups,
    forge_backup_log,
    game_adapter,
    horizon_console,
    hourly_backups as hb,
    native_daily,
    pumpkin_backup,
)
from omk.owner.admin import AdminError
from omk.owner.admin_maintenance import game_credential
from omk.owner.cte2_reset import Forge120ResetAdapter
from omk.owner.dj2_hybrid import HybridSlot
from omk.owner.horizon_reset import HorizonResetAdapter, _world
from omk.owner.operation_windows import record_window
from omk.shared.fs import regular, resolved

PROFILES = {
    "cte2": game_adapter.FORGE120,
    "horizon": horizon_console.ADAPTER,
    "pumpkin": game_adapter.PUMPKIN,
}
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
    if server == "pumpkin":
        pending = world.parent / pumpkin_backup.RESET_STAGING
        if pending.exists() or pending.is_symlink():
            raise AdminError("An unfinished Pumpkin dimension reset needs review")
        return pumpkin_backup.active_invocation(
            "omk-pumpkin@pumpkin.service", world.parent, allow_stopped=True
        )
    if server == "horizon":
        if _world(config.servers[server]) != world:
            raise AdminError("Unexpected Horizon world")
        return HorizonResetAdapter(config, server).invocation(allow_stopped=True)
    admin_backups.local_engine()
    return Forge120ResetAdapter(config, server).invocation(allow_stopped=True)


def _announce(endpoint, secret, state, root):
    try:
        if game_adapter.is_pumpkin(endpoint):
            game_adapter.pumpkin_backup_notice(endpoint, secret, state)
        elif horizon_console.is_horizon(endpoint):
            horizon_console.backup_notice(endpoint, secret, state)
        else:
            forge_backup_log.notify_forge(
                lambda text: command(endpoint, secret, text, timeout=8), state, root
            )
    except ERRORS as error:
        print(f"Backup notice {state} failed ({type(error).__name__})", file=sys.stderr)


# Forge 1.20 shares the RCON reply buffer across clients. A concurrent
# status request can clear the buffer or append its own text during flush.
_LOG_PREFIX = (
    rb"^\[\d{2}[A-Za-z]{3}\d{4} \d\d:\d\d:\d\d\.\d{3}\] "
    rb"\[Server thread/INFO\] \[net\.minecraft\.server\.MinecraftServer/\]: "
)
_SAVE_EVENTS = re.compile(
    _LOG_PREFIX
    + rb"(ThreadedAnvilChunkStorage: All dimensions are saved|\[Rcon: Saved the game\])\r?\n",
    re.MULTILINE,
)


def _save_cursor(world):
    log = forge_backup_log.cursor(world.parent)
    level = world / "level.dat"
    try:
        if log and regular(level, world):
            return log, level.stat()
    except OSError:
        pass
    return None


def _confirm_overlap(world, before, reply):
    if not before or (
        reply.strip()
        and not any(
            item in reply
            for item in ("Saved the game", "players online", "Mean tick time:", "TPS:")
        )
    ):
        return False
    if "could not" in reply.lower() or "failed" in reply.lower():
        return False
    log, level = before
    current = world / "level.dat"
    for _ in range(10):
        data = forge_backup_log.appended(world.parent, log)
        if data is None or not regular(current, world):
            return False
        # Require a fresh level.dat and just one ordered pair from the main
        # thread. Discard history, player chat and ambiguous saves.
        if current.stat().st_mtime_ns > level.st_mtime_ns and _SAVE_EVENTS.findall(
            data
        ) == [
            b"ThreadedAnvilChunkStorage: All dimensions are saved",
            b"[Rcon: Saved the game]",
        ]:
            print("CTE2 save confirmed by fresh main-thread log after RCON overlap")
            return True
        time.sleep(0.05)
    return False


def _save(config, server, folder, world, stage):
    identity = _identity(config, server, world)
    if identity is None:
        stage("offline")
        return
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
    _announce(endpoint, secret, "started", world.parent)
    complete = False
    try:
        if server == "cte2":
            before = _save_cursor(world)
            game_adapter.save_forge120(
                endpoint,
                secret,
                command,
                confirm_overlap=lambda reply: _confirm_overlap(world, before, reply),
            )
        elif server == "pumpkin":
            pumpkin_backup.save_live(world.parent, identity, endpoint, secret)
        else:
            game_adapter.menu_action(endpoint, secret, "save", world.parent, command)
        verify()
        hb.copy_stable(
            world,
            folder,
            stage,
            verify,
            plan=plan,
            read_input=pumpkin_backup._input if server == "pumpkin" else hb.inventory,
        )
        complete = True
    finally:
        _announce(endpoint, secret, "complete" if complete else "failed", world.parent)
        record_window(config, server, "hourly_backup", started, time.time())


def _refresh_archives(config, server, folder, phase):
    root = config.servers[server]
    if server == "horizon":
        if len(hb._exports(folder)) < hb.RETENTION and (root / "backups").is_dir():
            native_daily.sync(config, server, folder)
    elif server == "cte2":
        # A newly configured, stopped instance may not have made its first ZIP.
        source = root / "simplebackups"
        initial_stop = phase == "offline" and not (folder / "hybrid.json").exists()
        if initial_stop and not (folder / "native-daily.json").exists():
            if not source.exists() and not source.is_symlink():
                return
            if (
                source.is_dir()
                and not source.is_symlink()
                and not any(source.iterdir())
            ):
                return
        native_daily.sync(config, server, folder)
        if not native_daily.exports(config, server, folder):
            raise AdminError("No verified native ZIPs")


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
            _refresh_archives(config, server, folder, phase)
        except ERRORS as error:
            failed = failed or "daily"
            print(
                f"{server} ZIP export unavailable ({type(error).__name__})",
                file=sys.stderr,
            )
        if failed:
            hb._write(config, folder / "run.json", "failed", step=failed)
            return False
        if phase not in {"duplicate_half", "offline"}:
            stage("complete")
        return True
