"""Read-only view of configured servers, current metrics and recent operations."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from omk.accounts.drasl import DraslClient, DraslError
from omk.owner.admin import AdminError, _private_path, _read_json, load_operator_config
from omk.owner.owner_result import TERMINAL, OperationView, ServerId
from omk.owner.panels.owner_metrics import Metric

MAX_CANDIDATES = 2000
MAX_OPERATIONS = 128


class GameOverview(BaseModel):
    """Expose the current measurements for one configured game server."""

    model_config = ConfigDict(extra="forbid", strict=True)
    server_id: ServerId
    metrics: list[Metric] = Field(max_length=3)


class Overview(BaseModel):
    """Aggregate configured server status for the owner dashboard."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1] = 1
    action: Literal["owner.overview"] = "owner.overview"
    ok: bool
    server_ids: list[ServerId] = Field(default_factory=list, max_length=100)
    console_servers: list[ServerId] = Field(
        default_factory=list, max_length=100, exclude_if=lambda servers: not servers
    )
    operations: list[OperationView] = Field(
        default_factory=list, max_length=MAX_OPERATIONS
    )
    skipped: int = Field(default=0, ge=0, le=MAX_OPERATIONS)
    truncated: bool = False
    selected_server: ServerId | None = None
    metrics_status: Literal["disabled", "available", "partial", "unavailable"] = (
        "disabled"
    )
    metrics: list[Metric] = Field(default_factory=list, max_length=6)
    game_servers: list[GameOverview] | None = Field(
        default=None, max_length=100, exclude_if=lambda rows: rows is None
    )
    player_limits: dict[ServerId, Annotated[int, Field(ge=1, le=100_000)]] = Field(
        default_factory=dict, max_length=100, exclude_if=lambda limits: not limits
    )
    error: Literal["invalid_configuration", "overview_unavailable"] | None = None


def _player_limits(config):
    if not config.servers:
        return {}
    try:
        settings = _read_json(
            _private_path(config.private, "player-status.json"), config.private
        )
        if (
            set(settings) != {"schema", "origin"}
            or type(settings["schema"]) is not int
            or settings["schema"] != 1
            or not isinstance(settings["origin"], str)
        ):
            return {}
        snapshot = DraslClient(settings["origin"], timeout=1).request(
            "GET", "/servers/status"
        )
    except AdminError, DraslError, OSError, ValueError, RecursionError:
        return {}
    servers = snapshot.get("servers") if isinstance(snapshot, dict) else None
    if not isinstance(servers, dict):
        return {}
    limits = {}
    for server in config.servers:
        status = servers.get(server)
        if isinstance(status, dict) and status.get("state") == "online":
            maximum = status.get("max")
            if type(maximum) is int and 1 <= maximum <= 100_000:
                limits[server] = maximum
    return limits


def sample(config, server=None, *, include_all=False, include_player_limits=False):
    from omk.owner import (  # noqa: PLC0415
        admin_backups,
        admin_maintenance,
        admin_restores,
    )
    from omk.owner.panels import owner_metrics  # noqa: PLC0415

    readers = {
        "backups": admin_backups.read_record,
        "maintenance": admin_maintenance.read_record,
        "restores": admin_restores.read_record,
    }
    candidates = []
    truncated = False
    # Scan each directory with an explicit bound; never recursively walk userdata.
    for kind in readers:
        folder = _private_path(config.private, kind)
        if not folder.exists():
            continue
        for count, entry in enumerate(folder.iterdir()):
            if count >= MAX_CANDIDATES:
                truncated = True
                break
            if not re.fullmatch(r"[a-f0-9]{32}\.json", entry.name):
                continue
            candidates.append((entry.lstat().st_mtime_ns, kind, entry.stem))
    candidates.sort(reverse=True)
    truncated |= len(candidates) > MAX_OPERATIONS
    operations, skipped = [], 0
    for _, kind, identity in candidates[:MAX_OPERATIONS]:
        try:
            record = readers[kind](config, identity)
            operation = OperationView(
                id=identity,
                kind=kind,
                server_id=record["server"],
                phase=record["stage"],
                terminal=record["stage"] in TERMINAL[kind],
                backup_operation_id=record.get("backup_operation"),
            )
            if operation.server_id not in config.servers:
                raise ValueError("Server no longer allowlisted")
            operations.append(operation)
        except AdminError, OSError, ValueError, KeyError, TypeError:
            skipped += 1
    servers = sorted(config.servers, key=lambda value: (value != "dj2", value))
    selected = server if server is not None else next(iter(servers), None)
    if selected is not None and selected not in config.servers:
        raise AdminError("Unknown server")
    metric_status, metrics = owner_metrics.sample(config, selected)
    game_servers = None
    if include_all:
        game_servers = []
        for game_server in servers:
            readings = (
                metrics
                if game_server == selected
                else owner_metrics.sample(config, game_server)[1]
            )
            game_servers.append(
                GameOverview(
                    server_id=game_server,
                    metrics=[
                        Metric.model_validate(row)
                        for row in readings
                        if row["key"].startswith("game_")
                    ],
                )
            )
    return Overview(
        ok=True,
        server_ids=servers,
        console_servers=sorted(config.game_consoles),
        operations=operations,
        skipped=skipped,
        truncated=truncated,
        selected_server=selected,
        metrics_status=metric_status,
        metrics=metrics,
        game_servers=game_servers,
        player_limits=_player_limits(config) if include_player_limits else {},
    ).model_dump(mode="json")


def run(path, server=None, *, include_all=False, include_player_limits=False):
    try:
        config = load_operator_config(path)
    except Exception:
        return Overview(ok=False, error="invalid_configuration").model_dump(mode="json")
    try:
        return sample(
            config,
            server,
            include_all=include_all,
            include_player_limits=include_player_limits,
        )
    except Exception:
        # No paths, credential material or raw journal errors cross this boundary.
        return Overview(ok=False, error="overview_unavailable").model_dump(mode="json")
