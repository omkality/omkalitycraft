"""Set the interval of the two native automatic ZIP writers, never start a second writer."""

import argparse
import os
import re
import sys
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from omk.deployment.ingress import operations_clear
from omk.labs.recovery.recovery_console import command
from omk.owner import admin_backups, cte2_interval, horizon_console
from omk.owner.admin import load_operator_config
from omk.owner.admin_maintenance import game_credential
from omk.owner.game_adapter import player_roster
from omk.shared.fs import regular, resolved

ACTIVE = 30
IDLE = 360
STAMP = r"(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})"
# Only automatic Horizon archives participate. In Simple Backups a completed
# full manual archive covers the same files and may also establish a baseline.
LAYOUT = {
    "cte2": ("forge120-rcon-v1", "simplebackups", rf"world_{STAMP}\.zip", "playerdata"),
    "horizon": ("horizon-http-v1", "backups", rf"{STAMP}-auto\.zip", "players/data"),
}


def _last_start(root, folder, pattern):
    directory = root / folder
    if resolved(directory) != directory:
        raise ValueError("Unexpected native archive directory")
    latest = max(
        (p for p in directory.iterdir() if re.fullmatch(pattern, p.name)),
        key=lambda p: p.name,
        default=None,
    )
    if latest is None or not regular(latest, root):
        return None
    # Both production game processes use UTC. File completion time alone could
    # hide a disconnect during compression. Round down to the start second.
    stamp = re.fullmatch(pattern, latest.name)[1]
    start = datetime.strptime(stamp, "%Y-%m-%d_%H-%M-%S").replace(tzinfo=UTC)
    before = latest.stat()
    if before.st_nlink != 1 or start.timestamp() > time.time():
        return None
    with zipfile.ZipFile(latest) as archive:
        if archive.getinfo("world/level.dat").file_size == 0:
            return None
    after = latest.stat()
    if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns:
        return None
    return min(before.st_mtime_ns, int(start.timestamp()) * 10**9)


def _interval(root, server, endpoint, credential):
    if player_roster(endpoint, credential, command):
        return ACTIVE
    _, folder, pattern, subdir = LAYOUT[server]
    try:
        start = _last_start(root, folder, pattern)
        players = root / "world" / subdir
        if start is None or resolved(players) != players:
            return ACTIVE
        # The game persists each player on logout, including sessions that
        # start and finish between two roster samples. Keep the fast interval
        # until a completed archive postdates the last player write.
        for path in players.iterdir():
            if path.suffix == ".dat" and (
                not regular(path, root) or path.stat().st_mtime_ns >= start
            ):
                return ACTIVE
    except OSError, KeyError, ValueError, zipfile.BadZipFile:
        return ACTIVE
    return IDLE


def update(config, server, *, inspect_only=False):
    """Select the native interval under the owner lock. Do not retry mutations."""
    if server not in LAYOUT or server not in config.game_consoles:
        raise ValueError("Expected CTE2 or Horizon")
    with admin_backups.locked(config):
        operations_clear(config, server)
        if config.game_consoles[server].adapter != LAYOUT[server][0]:
            raise ValueError("Unexpected game console")
        root = config.servers[server]
        endpoint, credential = game_credential(config, server)
        minutes = _interval(root, server, endpoint, credential)
        changed = False
        if not inspect_only:
            if server == "cte2":
                changed = cte2_interval.set_interval(root, minutes)
            else:
                changed = horizon_console.set_backup_interval(
                    endpoint, credential, minutes
                )
        return minutes, changed


def main():
    """Run one observation, leaving native scheduling in force between observations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--server", choices=tuple(LAYOUT), required=True)
    parser.add_argument("--inspect", action="store_true")
    args = parser.parse_args()
    try:
        minutes, changed = update(
            load_operator_config(args.config), args.server, inspect_only=args.inspect
        )
    except admin_backups.OwnerBusy:
        print("Owner busy, existing native interval remains in force")
        return 0
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(
            f"Native backup schedule unavailable ({type(error).__name__})",
            file=sys.stderr,
        )
        return 1
    if changed or args.inspect:
        print(f"{args.server} interval_minutes={minutes} changed={changed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
