"""Publish one current TPS observation per console for Telegraf."""

import argparse
import math
import os
import tempfile
import time
from pathlib import Path

from omk.labs.recovery.recovery_console import command
from omk.owner import horizon_console
from omk.owner.admin import load_operator_config
from omk.owner.game_adapter import FORGE120, PUMPKIN, menu_action, pumpkin_ticks
from omk.owner.panels.owner_console import game_credential
from omk.owner.panels.owner_metrics import forge_tps_reading
from omk.shared.fs import regular, resolved

OUTPUT = Path("/var/lib/omk-console-tps")
ADAPTERS = {"cte2": FORGE120, "horizon": horizon_console.ADAPTER, "pumpkin": PUMPKIN}


def _publish(path, server, tps):
    if type(tps) not in {int, float} or not math.isfinite(tps) or not 0 <= tps <= 20:
        raise ValueError("Invalid game TPS")
    if resolved(path.parent) != path.parent or not path.parent.is_dir():
        raise ValueError("Invalid TPS output directory")
    if os.name == "posix":
        info = path.parent.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("Untrusted TPS output directory")
    if path.exists(follow_symlinks=False) and not regular(path, path.parent):
        raise ValueError("Invalid TPS output file")

    # Telegraf may reread this point. Preserve the observation time as a field
    # so a stopped sampler cannot keep an old value fresh in Prometheus.
    line = f"omk_console,service={server} tps={float(tps)},sampled_seconds={int(time.time())}\n"
    fd, name = tempfile.mkstemp(dir=path.parent)
    pending = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(line.encode("ascii"))
        pending.chmod(0o644)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def sample(config, server, *, output=OUTPUT):
    """Atomically replace the selected profile's numeric point on a valid reading."""
    if (
        server not in ADAPTERS
        or server not in config.game_consoles
        or config.game_consoles[server].adapter != ADAPTERS[server]
    ):
        raise ValueError("Unsupported TPS source")
    endpoint, password = game_credential(config, server)
    if server == "pumpkin":
        reading = pumpkin_ticks(config.servers[server])
    elif server == "horizon":
        reading = forge_tps_reading(
            menu_action(endpoint, password, "tps", config.servers[server], command)
        )
    else:
        reading = forge_tps_reading(command(endpoint, password, "forge tps", timeout=2))
    if reading is None:
        raise ValueError("Game returned no overall TPS")
    _publish(output / f"{server}.lp", server, reading[1])


def main():
    """Sample one configured server from the private host monitoring timer."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--server", required=True, choices=ADAPTERS)
    args = parser.parse_args()
    try:
        sample(load_operator_config(args.config), args.server)
    except OSError, RuntimeError, ValueError, KeyError:
        parser.exit(1, "Could not collect the private game TPS sample\n")


if __name__ == "__main__":
    main()
