"""Common game operations over the private management endpoints."""

import json
import re
import time
from pathlib import Path
from uuid import UUID, uuid4

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from omk.labs.recovery.recovery_console import (
    BACKUP_CHAT,
    ConsoleConfig,
    ConsoleError,
    online_players,
)
from omk.owner import horizon_console
from omk.owner.dj2_save import DJ2_SAVE_COMMAND, DJ2_SAVE_TIMEOUT, confirm_dj2_save
from omk.shared.fs import regular

PUMPKIN = "pumpkin-msmp-v1"
FORGE112 = "omk-core112-rcon-v1"
FORGE120 = "forge120-rcon-v1"
FORGE_ACTIONS = {"players": "list uuids", "tps": "forge tps", "save": "save-all flush"}
_NAME = re.compile(r"[A-Za-z0-9_]{1,16}")


def is_pumpkin(endpoint) -> bool:
    """Identify a configured Pumpkin management endpoint."""
    return getattr(endpoint, "adapter", None) == PUMPKIN


def moderation_files(endpoint: ConsoleConfig) -> tuple[str, str]:
    """Return the game-relative projection and receipt paths for UUID restrictions."""
    if horizon_console.is_horizon(endpoint):
        rules = "project-moderation.json"
    elif is_pumpkin(endpoint):
        rules = "plugins/data/omkality-utilities/project-moderation.json"
    else:
        rules = "kubejs/config/omk-project-moderation.json"
    return rules, f"{rules.removesuffix('.json')}.applied.json"


def _msmp(endpoint: ConsoleConfig, secret: str, method: str, params=None, *, timeout=4):
    if (
        not is_pumpkin(endpoint)
        or endpoint.host != "127.0.0.1"
        or not isinstance(secret, str)
        or not re.fullmatch(r"[A-Za-z0-9]{40}", secret)
    ):
        raise ConsoleError("Invalid Pumpkin management configuration")
    request_id = uuid4().hex
    request = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        request["params"] = params
    deadline = time.monotonic() + timeout
    try:
        with connect(
            f"ws://127.0.0.1:{endpoint.port}/",
            additional_headers={"Authorization": f"Bearer {secret}"},
            proxy=None,
            compression=None,
            open_timeout=min(timeout, 2),
            close_timeout=1,
            max_size=65536,
            max_queue=8,
        ) as ws:
            ws.send(json.dumps(request))
            for _ in range(32):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                response = json.loads(ws.recv(timeout=remaining))
                if not isinstance(response, dict) or response.get("jsonrpc") != "2.0":
                    break
                if "id" not in response and isinstance(response.get("method"), str):
                    continue
                if (
                    response.get("id") != request_id
                    or "result" not in response
                    or "error" in response
                ):
                    break
                return response["result"]
    except OSError, ValueError, WebSocketException:
        pass
    raise ConsoleError("Pumpkin management operation did not return a valid result")


def pumpkin_backup_notice(endpoint, secret, state):
    """Request a public backup announcement through the local management API."""
    message = BACKUP_CHAT[state].removeprefix("say ")
    if (
        _msmp(
            endpoint,
            secret,
            "minecraft:server/system_message",
            [{"message": {"literal": message}, "overlay": False}],
        )
        is not True
    ):
        raise ConsoleError("Pumpkin did not confirm the backup announcement")


def _players(rows, id_key="id") -> dict[str, str]:
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ConsoleError("Invalid native game roster")
    result = {}
    names = set()
    for row in rows:
        try:
            uid, name = str(UUID(row[id_key])), row["name"]
        except KeyError, TypeError, ValueError, AttributeError:
            raise ConsoleError("Invalid native game roster entry") from None
        if (
            not isinstance(name, str)
            or not _NAME.fullmatch(name)
            or uid in result
            or name.casefold() in names
        ):
            raise ConsoleError("Invalid native game roster entry")
        result[uid] = name
        names.add(name.casefold())
    return result


def player_roster(endpoint, credential, rcon) -> dict[str, str]:
    """Get the online identity map for the selected game."""
    if is_pumpkin(endpoint):
        return _players(_msmp(endpoint, credential, "minecraft:players"))
    if horizon_console.is_horizon(endpoint):
        return _players(horizon_console.player_rows(endpoint, credential), "uuid")
    return online_players(rcon(endpoint, credential, FORGE_ACTIONS["players"]))


def pumpkin_ticks(root: Path) -> tuple[float, float]:
    """Read the fresh tick measurement emitted by the Pumpkin utilities plugin."""
    path = root / "plugins/data/omkality-utilities/metrics.json"
    if not regular(path, root):
        raise ConsoleError("Pumpkin tick measurement unavailable")
    with path.open("rb") as stream:
        raw = stream.read(513)
    if len(raw) > 512:
        raise ConsoleError("Invalid Pumpkin tick measurement")
    try:
        row = json.loads(raw)
        stamp, mspt, tps = (row[key] for key in ("time", "mspt", "tps"))
        if (
            type(stamp) not in {float, int}
            or type(mspt) not in {float, int}
            or type(tps) not in {float, int}
            or not -1 <= time.time() - stamp <= 15
            or not 0 <= tps <= 20
            or not 0 <= mspt <= 1e6
        ):
            raise ValueError
        return float(mspt), float(tps)
    except KeyError, TypeError, ValueError:
        raise ConsoleError("Pumpkin tick measurement unavailable") from None


def save_forge120(endpoint, credential, rcon, *, confirm_overlap=None) -> str:
    """Wait for Forge 1.20 to confirm that its save-and-flush command finished."""
    reply = rcon(endpoint, credential, FORGE_ACTIONS["save"], timeout=60)
    if reply.strip().endswith("Saved the game"):
        return reply
    if confirm_overlap is not None and confirm_overlap(reply):
        return reply
    raise ConsoleError("Forge 1.20 did not acknowledge the world save")


def menu_action(endpoint, credential, action, root: Path, rcon) -> str:
    """Dispatch one named owner menu action without relaying free-form commands."""
    horizon = horizon_console.is_horizon(endpoint)
    if not horizon and not is_pumpkin(endpoint):
        if action == "save":
            if endpoint.adapter == FORGE120:
                return save_forge120(endpoint, credential, rcon)
            if endpoint.adapter != FORGE112:
                raise ConsoleError("Unsupported Forge save adapter")
            reply = rcon(
                endpoint, credential, DJ2_SAVE_COMMAND, timeout=DJ2_SAVE_TIMEOUT
            )
            return confirm_dj2_save(reply)
        return rcon(endpoint, credential, FORGE_ACTIONS[action])
    if action == "players":
        rows = player_roster(endpoint, credential, rcon)
        return (
            "\n".join(f"{name} · {uid}" for uid, name in rows.items())
            or "В игре никого нет."
        )
    if action == "tps":
        if horizon:
            return horizon_console.tps_report(endpoint, credential)
        mspt, tps = pumpkin_ticks(root)
        return f"Overall: Mean tick time: {mspt:.2f} ms. Mean TPS: {tps:.2f}"
    if action == "save":
        if horizon:
            horizon_console.save(endpoint, credential)
            return "Horizon завершил сохранение мира."
        if (
            _msmp(endpoint, credential, "minecraft:server/save", [True], timeout=30)
            is True
        ):
            return "Pumpkin завершил команду сохранения мира."
        raise ConsoleError("Pumpkin did not acknowledge the save")
    raise ValueError("Unsupported game menu action")


def kick_player(endpoint, credential, identity, reason, rcon) -> bool:
    """Disconnect a current player using the implementation for its game."""
    if is_pumpkin(endpoint):
        uid = str(UUID(identity))
        result = _msmp(
            endpoint,
            credential,
            "minecraft:players/kick",
            [[{"player": {"id": uid}, "message": {"literal": reason}}]],
        )
        return isinstance(result, list) and any(
            isinstance(row, dict) and row.get("id") == uid for row in result
        )
    players = player_roster(endpoint, credential, rcon)
    if name := players.get(identity):
        if horizon_console.is_horizon(endpoint):
            return horizon_console.kick(endpoint, credential, name, reason)
        rcon(endpoint, credential, f"kick {name} {reason}")
    return identity not in player_roster(endpoint, credential, rcon)
