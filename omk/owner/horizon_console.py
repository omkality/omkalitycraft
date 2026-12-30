"""Call the Horizon supervisor through its private loopback control API."""

import json
import os
import re
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from uuid import uuid4

from omk.labs.recovery.recovery_console import ConsoleConfig, ConsoleError
from omk.owner.owner_access import require_private
from omk.shared.fs import regular

ADAPTER = "horizon-http-v1"
_TOKEN = re.compile(r"[0-9a-f]{32}")
_DIMENSION = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
_LIMIT = 256 * 1024
_BACKUP_INTERVALS = {30: "30m", 360: "6h"}
_BACKUP_KEEP = 13
_DIMENSION_LABELS = {
    "minecraft:overworld": "Верхний мир",
    "minecraft:the_nether": "Незер",
    "minecraft:the_end": "Край",
}


def is_horizon(endpoint) -> bool:
    """Identify a configured Horizon control endpoint."""
    return getattr(endpoint, "adapter", None) == ADAPTER


def read_token(root: Path, endpoint: ConsoleConfig) -> str:
    """Read the rotating token for the exact configured local listener."""
    path = root / ".horizon/api.json"
    try:
        if not regular(path, root):
            raise ValueError
        if os.name == "posix" and os.geteuid() == 0:
            # The privileged owner broker can read the dedicated game user's token.
            owner = root.stat().st_uid
            folder, file = path.parent.stat(), path.stat()
            if (
                folder.st_uid != owner
                or file.st_uid != owner
                or folder.st_mode & 0o022
                or file.st_mode & 0o077
            ):
                raise ValueError
        else:
            require_private(path, secret=True)
        with path.open("rb") as stream:
            raw = stream.read(1025)
        if len(raw) > 1024:
            raise ValueError
        row = json.loads(raw)
        token = row["token"]
        if (
            row["address"] != f"127.0.0.1:{endpoint.port}"
            or type(row["pid"]) is not int
            or row["pid"] <= 0
            or not isinstance(token, str)
            or not _TOKEN.fullmatch(token)
        ):
            raise ValueError
        return token
    except KeyError, TypeError, OSError, ValueError:
        raise ConsoleError("Horizon control credentials are unavailable") from None


def _method(route, body):
    if body is None:
        return "GET"
    if route != "config":
        return "POST"
    # Only the native automatic scheduler is writable through this adapter.
    changes = body.get("changes") if isinstance(body, dict) else None
    if (
        not isinstance(changes, dict)
        or not changes
        or set(body) != {"changes"}
        or not changes.keys() <= {"backups.every", "backups.keep"}
        or changes.get("backups.every", "6h") not in _BACKUP_INTERVALS.values()
        or type(changes.get("backups.keep", _BACKUP_KEEP)) is not int
        or changes.get("backups.keep", _BACKUP_KEEP) != _BACKUP_KEEP
    ):
        raise ConsoleError("Invalid Horizon backup changes")
    return "PATCH"


def _request(endpoint, token, route, body=None, *, timeout=4):
    if (
        not is_horizon(endpoint)
        or endpoint.host != "127.0.0.1"
        or not isinstance(token, str)
        or not _TOKEN.fullmatch(token)
    ):
        raise ConsoleError("Invalid Horizon control configuration")
    connection = HTTPConnection("127.0.0.1", endpoint.port, timeout=timeout)
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    try:
        connection.request(
            _method(route, body),
            f"/api/v1/{route}",
            body=None if body is None else json.dumps(body).encode("utf-8"),
            headers=headers,
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError
        raw = response.read(_LIMIT + 1)
        if len(raw) > _LIMIT:
            raise ValueError
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except OSError, HTTPException, ValueError:
        raise ConsoleError(
            "Horizon control operation did not return a valid result"
        ) from None
    finally:
        connection.close()


def _backup_settings(endpoint, token):
    config = _request(endpoint, token, "config").get("config")
    values = config.get("backups") if isinstance(config, dict) else None
    if (
        not isinstance(values, dict)
        or set(values) != {"every", "keep"}
        or values["every"] not in ("24h", *_BACKUP_INTERVALS.values())
        or type(values["keep"]) is not int
        or values["keep"] not in (6, _BACKUP_KEEP)
    ):
        raise ConsoleError("Unexpected Horizon backup policy")
    return values


def set_backup_interval(endpoint, token, minutes: int) -> bool:
    """Apply a managed native backup policy once and verify it, returning False if current."""
    if type(minutes) is not int or minutes not in _BACKUP_INTERVALS:
        raise ConsoleError("Invalid Horizon backup interval")
    current = _backup_settings(endpoint, token)
    desired = {"every": _BACKUP_INTERVALS[minutes], "keep": _BACKUP_KEEP}
    changes = {
        f"backups.{key}": value
        for key, value in desired.items()
        if current[key] != value
    }
    if not changes:
        return False
    reply = _request(endpoint, token, "config", {"changes": changes})
    for key in ("saved", "applied"):
        fields = reply.get(key)
        if (
            not isinstance(fields, list)
            or len(fields) != len(changes)
            or not all(name in fields for name in changes)
        ):
            raise ConsoleError("Horizon did not confirm the requested backup changes")
    if (
        reply.get("running") is not True
        or reply.get("restart") != []
        or _backup_settings(endpoint, token) != desired
    ):
        raise ConsoleError("Horizon did not apply the backup policy live")
    return True


def _game(endpoint, token):
    status = _request(endpoint, token, "status")
    try:
        game = status["sample"]["game"]
        if status["phase"] != "running" or not isinstance(game, dict):
            raise ValueError
        return game
    except KeyError, TypeError, ValueError:
        raise ConsoleError("Horizon game sample is unavailable") from None


def _ticks(game):
    try:
        mspt, tps = game["mspt"]["average"], game["tps"]
        if (
            type(mspt) not in {int, float}
            or type(tps) not in {int, float}
            or not 0 <= mspt <= 1e6
            or not 0 <= tps <= 25
        ):
            raise ValueError
        # The measured tick frequency can briefly exceed the configured target.
        return float(mspt), min(float(tps), 20.0)
    except KeyError, TypeError, ValueError:
        raise ConsoleError("Horizon TPS is unavailable") from None


def player_rows(endpoint, token) -> list:
    """Read the authenticated supervisor's current player list."""
    roster = _request(endpoint, token, "players").get("online")
    if not isinstance(roster, list) or len(roster) > 1000:
        raise ConsoleError("Horizon roster is unavailable")
    return roster


def metrics(endpoint, token) -> dict[str, float]:
    """Project the latest Horizon engine sample onto shared dashboard metrics."""
    game = _game(endpoint, token)
    players = game.get("players")
    if not isinstance(players, list) or len(players) > 1000:
        raise ConsoleError("Horizon player count is unavailable")
    values = {"game_players": float(len(players))}
    try:
        mspt, tps = _ticks(game)
    except ConsoleError:
        return values
    return {**values, "game_tps": tps, "game_mspt": mspt}


def tps_report(endpoint, token) -> str:
    """Show measured server TPS and loaded dimension counts from the same sample."""
    game = _game(endpoint, token)
    mspt, tps = _ticks(game)
    lines = [f"Overall: Mean tick time: {mspt:.2f} ms. Mean TPS: {tps:.2f}"]
    levels = game.get("levels")
    if not isinstance(levels, list) or len(levels) > 128:
        return lines[0]
    for level in levels:
        if not isinstance(level, dict):
            continue
        name, chunks, entities = (
            level.get(key) for key in ("dimension", "chunks", "entities")
        )
        if (
            isinstance(name, str)
            and len(name) <= 128
            and _DIMENSION.fullmatch(name)
            and type(chunks) is int
            and chunks >= 0
            and type(entities) is int
            and entities >= 0
        ):
            lines.append(
                f"{_DIMENSION_LABELS.get(name, name)} · чанков {chunks} · сущностей {entities}"
            )
    return "\n".join(lines)


def save(endpoint, token) -> None:
    """Request one synchronous world save and require an engine acknowledgement."""
    output = _request(
        endpoint, token, "command", {"line": "save-all flush"}, timeout=30
    )
    lines = output.get("output")
    if not isinstance(lines, list) or "Saved the game" not in lines:
        raise ConsoleError("Horizon did not acknowledge the save")


def kick(endpoint, token, name, reason) -> bool:
    """Disconnect a player selected from the current authenticated roster."""
    return (
        _request(endpoint, token, "players/kick", {"name": name, "reason": reason}).get(
            "changed"
        )
        is True
    )


def backup(endpoint, token) -> str:
    """Request a single native backup and validate its exact generated filename."""
    label = "omk-" + uuid4().hex
    output = _request(endpoint, token, "backups", {"name": label}, timeout=15 * 60)
    name = output.get("name")
    if not isinstance(name, str) or not re.fullmatch(
        rf"\d{{4}}-\d{{2}}-\d{{2}}_\d{{2}}-\d{{2}}-\d{{2}}-{label}\.zip", name
    ):
        raise ConsoleError("Horizon did not acknowledge the backup")
    return name
