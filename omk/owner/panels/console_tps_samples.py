"""Keep a bounded history for game consoles without a Prometheus exporter."""

import argparse
import math
import time
from pathlib import Path

from omk.labs.recovery.recovery_console import command
from omk.owner.admin import (
    _private_path,
    _read_json,
    _write_private,
    load_operator_config,
)
from omk.owner.game_adapter import is_pumpkin, menu_action, pumpkin_ticks
from omk.owner.horizon_console import is_horizon
from omk.owner.panels.owner_console import game_credential
from omk.owner.panels.owner_metrics import forge_tps_reading

INTERVAL = 15
FRESH_SECONDS = 30
RETENTION_SECONDS = 3 * 3600 + FRESH_SECONDS
MAX_SAMPLES = RETENTION_SECONDS // INTERVAL + 2


def _file(config, server):
    if server not in config.game_consoles:
        raise ValueError("Server has no standalone game console")
    return _private_path(config.private, f"console-tps/{server}.json")


def _load(config, path):
    if not path.exists():
        return []
    document = _read_json(path, config.private)
    if set(document) != {"samples"}:
        raise ValueError("Invalid console TPS history")
    rows = document["samples"]
    if not isinstance(rows, list) or len(rows) > MAX_SAMPLES:
        raise ValueError("Invalid console TPS sample count")
    previous = -1
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 2
            or type(row[0]) is not int
            or row[0] <= previous
            or type(row[1]) not in {int, float}
            or not math.isfinite(row[1])
            or not 0 <= row[1] <= 20
        ):
            raise ValueError("Invalid console TPS sample")
        previous = row[0]
    return rows


def sample(config, server):
    """Append a fresh game measurement and atomically retire old values."""
    path = _file(config, server)
    endpoint, password = game_credential(config, server)
    if is_pumpkin(endpoint):
        reading = pumpkin_ticks(config.servers[server])
    elif is_horizon(endpoint):
        reading = forge_tps_reading(
            menu_action(endpoint, password, "tps", config.servers[server], command)
        )
    else:
        reading = forge_tps_reading(command(endpoint, password, "forge tps", timeout=2))
    if reading is None:
        raise ValueError("Game returned no overall TPS")
    stamp = int(time.time()) // 5 * 5
    rows = _load(config, path)
    retained = [row for row in rows if stamp - RETENTION_SECONDS <= row[0] < stamp][
        -(MAX_SAMPLES - 1) :
    ]
    _write_private(path, config.private, {"samples": [*retained, [stamp, reading[1]]]})


def history(config, server, start, end, step):
    """Project recorded measurements on the graph grid, with gaps on outages."""
    rows = iter(_load(config, _file(config, server)))
    upcoming = next(rows, None)
    latest = None
    for stamp in range(start, end + 1, step):
        readings = []
        while upcoming is not None and upcoming[0] <= stamp:
            latest = upcoming
            if stamp - latest[0] < step:
                readings.append(latest[1])
            upcoming = next(rows, None)
        if readings:
            yield stamp, min(readings)
        elif latest is not None and stamp - latest[0] < FRESH_SECONDS:
            yield stamp, latest[1]
        else:
            yield stamp, None


def main():
    """Sample one configured server from the private host monitoring timer."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--server", required=True)
    args = parser.parse_args()
    try:
        sample(load_operator_config(args.config), args.server)
    except OSError, RuntimeError, ValueError, KeyError:
        parser.exit(1, "Could not collect the private game TPS sample\n")


if __name__ == "__main__":
    main()
