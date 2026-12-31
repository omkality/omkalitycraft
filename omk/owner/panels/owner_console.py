"""Fixed owner actions over the configured private game adapter."""

import re
import stat
import unicodedata
from datetime import UTC, datetime
from itertools import islice
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from omk.game.project_permanent_bans import (
    USERS,
    load as load_permanent_bans,
)
from omk.labs.recovery.recovery_console import GAMEPLAY_ADAPTERS, normalize_game_command
from omk.owner import server_power
from omk.owner.admin import (
    _client,
    _credential,
    invitation_summary,
    load_operator_config,
)
from omk.owner.admin_maintenance import game_credential
from omk.owner.game_adapter import FORGE_ACTIONS, is_pumpkin, menu_action, player_roster
from omk.owner.horizon_console import is_horizon
from omk.owner.owner_result import ServerId
from omk.owner.panels import owner_backups, owner_mirrors

COMMANDS = FORGE_ACTIONS
VIEWS = {
    "roster",
    "permanent-bans",
    "invites",
    "player-names",
    "backup-status",
    "mirrors",
}
BACKUP_COMMANDS = {"backups", "backup-create"}
MAX_PLAYER_NAMES = 1000
MAX_ROSTER_LENGTH = 100 * MAX_PLAYER_NAMES


class InvitationEntry(BaseModel):
    """A private owner view of one unused registration code."""

    reference: str = Field(pattern=r"^[a-f0-9]{12}$")
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class ConsoleResult(BaseModel):
    """Describe the result returned by an owner console operation."""

    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    action: Literal["owner.console"] = "owner.console"
    server_id: ServerId
    command: Literal[
        "players",
        "roster",
        "permanent-bans",
        "invites",
        "player-names",
        "tps",
        "save",
        "backup-status",
        "mirrors",
        "backups",
        "backup-create",
        "server-start",
        "server-stop",
        "game-command",
    ]
    ok: bool
    effect: Literal["none", "unknown"]
    output: str = Field(default="", max_length=MAX_ROSTER_LENGTH)
    error: (
        Literal[
            "invalid_configuration",
            "console_unavailable",
            "backup_failed",
            "invalid_game_command",
            "unsupported_game_console",
        ]
        | None
    ) = None
    invitations: list[InvitationEntry] | None = Field(
        default=None, exclude_if=lambda rows: rows is None
    )
    backups: list[owner_backups.BackupEntry] | None = Field(
        default=None, max_length=6, exclude_if=lambda rows: rows is None
    )


def _project_members(config):
    values = _client(config).request("GET", USERS, token=_credential(config))
    if not isinstance(values, list) or len(values) > 1000:
        raise ValueError("Invalid player inventory")
    _, permanent = load_permanent_bans(config.private)
    names = set()
    banned = {}
    for user in values:
        players = user.get("players")
        if not isinstance(players, list):
            raise ValueError("Invalid account players")
        for row in players:
            name = row.get("name")
            if not isinstance(name, str) or not re.fullmatch(
                r"[A-Za-z0-9_]{1,16}", name
            ):
                raise ValueError("Invalid player name")
            if user.get("isLocked") is True and permanent.bans:
                profile = UUID(row["uuid"])
                ban = permanent.bans.get(profile)
                if ban is not None and ban.account == UUID(user["uuid"]):
                    banned[str(profile)] = name
                    continue
            names.add(name)
    return names, banned


def _roster(config, server, command):
    from omk.owner.panels.owner_presence import snapshot  # noqa: PLC0415

    names, banned = _project_members(config)
    presence = snapshot(
        config, names, credential=game_credential, command=command, selected=server
    )
    names.update(
        name
        for online in presence.online.values()
        for uid, name in online.items()
        if uid not in banned
    )
    if not names:
        return "В списке пока нет игроков."
    if len(names) > MAX_PLAYER_NAMES:
        raise ValueError("Too many players in project roster")
    ordered = sorted(names, key=str.casefold)
    lines = [f"{name:<16}  {presence.label(name)}" for name in ordered]
    if presence.unavailable:
        servers = ", ".join(name.upper() for name in sorted(presence.unavailable))
        lines[:0] = [f"Не удалось проверить, кто в игре · {servers}", ""]
    return "\n".join(lines)


def _simple_backups(config, server):
    folder = config.servers[server] / "simplebackups"
    output = (
        "Резервные копии · "
        + server
        + "\nПолная копия раз в сутки. До 6 копий и 12 ГБ."
    )
    try:
        if not folder.is_dir() or folder.resolve() != folder:
            return output + "\nСтатус хранилища недоступен."
        records = []
        for path in islice(folder.iterdir(), 65):
            if path.suffix != ".zip":
                continue
            entry = path.lstat()
            if stat.S_ISREG(entry.st_mode):
                records.append((entry.st_mtime, path.name, entry.st_size))
    except OSError:
        return output + "\nСтатус хранилища недоступен."
    if not records:
        return output + "\nГотовых архивов пока нет."
    rows = []
    for stamp, name, size in sorted(records, reverse=True)[:6]:
        date = datetime.fromtimestamp(stamp, UTC).strftime("%d.%m.%Y %H:%M UTC")
        rows.append(f"{date} · {size / 1024**2:.1f} МиБ\n{folder / name}")
    return output + "\n\n" + "\n".join(rows)


def _backup_status(config, server):
    endpoint = config.game_consoles.get(server)
    folder = config.private / "hourly-backups" / server
    if server in ("cte2", "horizon", "pumpkin") and any(
        (folder / name).is_file() for name in ("hybrid.json", "run.json")
    ):
        from omk.owner.hourly_backups import overview  # noqa: PLC0415

        return overview(config, server)
    if is_pumpkin(endpoint) or is_horizon(endpoint):
        entries = owner_backups.inventory(config, server)
        return (
            "\n".join(f"{row.clock} · {row.bytes / 1024**2:.1f} МиБ" for row in entries)
            or "Готовых архивов пока нет."
        )
    if server in config.game_consoles:
        return _simple_backups(config, server)
    from omk.owner.hourly_backups import overview  # noqa: PLC0415

    return overview(config, server)


def _view(config, action, server):
    if action == "mirrors":
        return owner_mirrors.mirror_status(config)
    if action == "backup-status":
        return _backup_status(config, server)
    if action == "player-names" and config.auth_origin is not None:
        names, banned = _project_members(config)
        return _nickname_list(names.union(banned.values()))
    if action == "permanent-bans":
        _, banned = _project_members(config)
        return (
            "\n".join(sorted(banned.values(), key=str.casefold))
            or "Бессрочных банов нет."
        )
    from omk.labs.recovery.recovery_console import (  # noqa: PLC0415
        command,
    )

    if action == "roster":
        return _roster(config, server, command)
    if action == "player-names":
        endpoint, password = game_credential(config, server)
        online = player_roster(endpoint, password, command)
        return _nickname_list(set(online.values()))
    raise ValueError("Unknown owner view")


def _nickname_list(names: set[str]) -> str:
    if len(names) > MAX_PLAYER_NAMES:
        raise ValueError("Too many player names")
    return "\n".join(sorted(names, key=lambda name: (name.casefold(), name)))


def _power(path, server, action, confirmed):
    reply = {"server_id": server, "command": action, "ok": False, "effect": "none"}
    try:
        config = load_operator_config(path)
        if confirmed is not True or server not in config.servers:
            raise ValueError
    except Exception:
        reply["error"] = "invalid_configuration"
    else:
        try:
            output = server_power.change(config, server, action)
            reply.update(ok=True, output=output)
        except server_power.BackupFailed:
            reply["error"] = "backup_failed"
        except Exception:
            reply.update(error="console_unavailable", effect="unknown")
    return ConsoleResult(**reply).model_dump(mode="json")


def run(path, server, action, *, confirmed=False, line=None):
    """Return private console output, a project view or a power receipt."""
    if action in server_power.ACTIONS:
        return _power(path, server, action, confirmed)
    if action == "game-command":
        return _game_command(path, server, line, confirmed)
    return _console(path, server, action, confirmed)


def _safe_output(output, limit, credential=None):
    if len(output) > limit or (credential is not None and credential in output):
        raise ValueError("Invalid console output")
    return "".join(
        char
        for char in output
        if char == "\n" or not unicodedata.category(char).startswith("C")
    )


def _game_command(path, server, line, confirmed):
    reply = {
        "server_id": server,
        "command": "game-command",
        "ok": False,
        "effect": "none",
    }
    try:
        config = load_operator_config(path)
        if confirmed is not True or server not in config.servers:
            raise ValueError("Explicit confirmation required")
    except Exception:
        reply["error"] = "invalid_configuration"
    else:
        try:
            text = normalize_game_command(line)
        except ValueError:
            reply["error"] = "invalid_game_command"
        else:
            _send_game_command(config, server, text, reply)
    return ConsoleResult(**reply).model_dump(mode="json")


def _send_game_command(config, server, line, reply):
    from omk.labs.recovery.recovery_console import owner_game_command  # noqa: PLC0415

    try:
        endpoint, credential = game_credential(config, server)
        if endpoint.adapter not in GAMEPLAY_ADAPTERS:
            reply["error"] = "unsupported_game_console"
            return
        # A mutation can reach the game before the transport loses its reply.
        reply["effect"] = "unknown"
        output = owner_game_command(endpoint, credential, line)
        reply.update(ok=True, output=_safe_output(output, 8192, credential))
    except Exception:
        reply["error"] = "console_unavailable"


def _console(path, server, action, confirmed):
    effect = "none"
    try:
        config = load_operator_config(path)
        if (
            server not in config.servers
            or action not in COMMANDS.keys() | VIEWS | BACKUP_COMMANDS
        ):
            raise ValueError("Unknown console action or server")
        if action in {"save", "backup-create"} and not confirmed:
            raise ValueError("Explicit confirmation required")
        from omk.labs.recovery.recovery_console import command  # noqa: PLC0415

        if action in COMMANDS:
            endpoint, password = game_credential(config, server)
    except Exception:
        return ConsoleResult(
            server_id=server,
            command=action,
            ok=False,
            effect=effect,
            error="invalid_configuration",
        ).model_dump(mode="json")
    try:
        # A mutation can reach the game before the transport loses its reply.
        effect = "unknown" if action in {"save", "backup-create"} else "none"
        invitations = None
        backups = None
        if action == "invites":
            invitations = [
                InvitationEntry(reference=reference, code=code, date=date)
                for reference, code, date in invitation_summary(config)
            ]
            if len({row.reference for row in invitations}) != len(invitations):
                raise ValueError("Ambiguous invitation inventory")
            output = ""
        elif action == "backups":
            backups = owner_backups.inventory(config, server)
            output = "Копии на VPS" if backups else "Готовых архивов пока нет."
        elif action == "backup-create":
            backups = [owner_backups.create(config, server)]
            output = "Копия на VPS готова."
        elif action in VIEWS:
            output = _view(config, action, server)
        else:
            output = menu_action(
                endpoint, password, action, config.servers[server], command
            )
        limit = {
            "roster": MAX_ROSTER_LENGTH,
            "player-names": MAX_PLAYER_NAMES * 17 - 1,
        }.get(action, 8192)
        output = _safe_output(output, limit, password if action in COMMANDS else None)
        return ConsoleResult(
            server_id=server,
            command=action,
            ok=True,
            effect=effect,
            output=output,
            invitations=invitations,
            backups=backups,
        ).model_dump(mode="json")
    except Exception:
        return ConsoleResult(
            server_id=server,
            command=action,
            ok=False,
            effect=effect,
            error="console_unavailable",
        ).model_dump(mode="json")
