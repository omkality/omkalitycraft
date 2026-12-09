"""Combine live game rosters and retained connection logs for owner views."""

import gzip
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import islice

from omk.observability.diagnostics import regular
from omk.owner.game_adapter import is_pumpkin, player_roster
from omk.owner.horizon_console import is_horizon
from omk.owner.hourly_backup_schedule import MINECRAFT_STYLE, MOSCOW

_TIME = re.compile(
    r"^\[(?:(\d{4}-\d{2}-\d{2}|\d{2}[A-Za-z]{3}\d{4}) )?"
    r"(\d{2}:\d{2}:\d{2})(?:\.\d+)?\]"
)
_EVENT = re.compile(
    r" \[Server thread/INFO\] "
    r"\[(?:minecraft/(?:MinecraftServer|DedicatedServer)|"
    r"net\.minecraft\.server\.(?:MinecraftServer|dedicated\.DedicatedServer))/?\]: "
    r"([A-Za-z0-9_]{1,16}) (?:joined|left) the game$"
)
_LOGIN = re.compile(
    r" \[Server thread/INFO\] \[(?:minecraft/PlayerList|"
    r"net\.minecraft\.server\.(?:management|players)\.PlayerList)/?\]: "
    r"([A-Za-z0-9_]{1,16})\[[^\]\n]+\] logged in with entity id \d+ at .+"
)
_PUMPKIN_EVENT = re.compile(
    r"(?:(\d{4}-\d{2}-\d{2}) )?(\d{2}:\d{2}:\d{2})\s+INFO\s+"
    r"([A-Za-z0-9_]{1,16}) (?:joined|left) the game$"
)
_HORIZON_EVENT = re.compile(
    r" \[Server thread/INFO\]: System chat: ([A-Za-z0-9_]{1,16})"
    r" (?:joined|left) the game$"
)
_ROTATED = re.compile(r"(\d{4}-\d{2}-\d{2})-([1-9]\d*)\.log\.gz")
_ROLLING = re.compile(r"latest-([1-9]\d*)\.log\.gz")
_MAX_FILE = 2 * 1024**2
_MAX_ARCHIVES = 14


@dataclass
class Presence:
    """Keep live server membership and the most recent retained event per name."""

    online: dict[str, dict[str, str]] = field(default_factory=dict)
    last_seen: dict[str, tuple[datetime, str]] = field(default_factory=dict)
    unavailable: set[str] = field(default_factory=set)

    def label(self, name, *, uid=None):
        """Render a concise presence label without guessing when a query fails."""
        active = [
            server.upper()
            for server, players in self.online.items()
            if uid in players
            or (
                uid is None
                and name.casefold() in {n.casefold() for n in players.values()}
            )
        ]
        if active:
            return "В игре · " + ", ".join(active)
        if (previous := self.last_seen.get(name.casefold())) is not None:
            stamp, server = previous
            clock = stamp.astimezone(MOSCOW).strftime("%d.%m.%Y %H:%M МСК")
            return f"Последний раз · {server.upper()} · {clock}"
        if self.unavailable:
            return "Статус недоступен"
        return "Не в игре · нет записи о входе"


def _sources(root):
    log_dir = root / "logs"
    current = log_dir / "latest.log"
    if regular(current, root):
        yield current, datetime.fromtimestamp(current.stat().st_mtime, UTC).date()
    archives = []
    for path in islice(log_dir.iterdir(), 256):
        dated = _ROTATED.fullmatch(path.name)
        if not (dated or _ROLLING.fullmatch(path.name)) or not regular(path, root):
            continue
        stamp = datetime.fromtimestamp(path.stat().st_mtime, UTC)
        day = datetime.fromisoformat(dated[1]).date() if dated else stamp.date()
        archives.append((day, stamp, path))
    for day, _, path in sorted(archives, reverse=True)[:_MAX_ARCHIVES]:
        yield path, day


def _events(root, names, now, *, pumpkin=False, horizon=False):
    latest = {}
    oldest = datetime.min.replace(tzinfo=UTC)
    for path, file_date in _sources(root):
        day = file_date
        if path.suffix == ".gz":
            with gzip.open(path, "rb") as stream:
                data = stream.read(_MAX_FILE + 1)
            if len(data) > _MAX_FILE:
                continue
        else:
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - _MAX_FILE))
                data = stream.read(_MAX_FILE)
        next_time = None
        for raw in reversed(data.decode("utf-8", errors="replace").splitlines()):
            line = MINECRAFT_STYLE.sub("", raw)
            clock = _TIME.match(line)
            pumpkin_event = _PUMPKIN_EVENT.fullmatch(line) if pumpkin else None
            if clock is None and pumpkin_event is None:
                continue
            clock = clock or pumpkin_event
            logged_date = clock[1]
            try:
                if logged_date and "-" not in logged_date:
                    logged_date = datetime.strptime(logged_date, "%d%b%Y").date()
                when = datetime.fromisoformat(f"{logged_date or day}T{clock[2]}+00:00")
            except ValueError:
                continue
            if (
                clock[1] is None
                and next_time
                and when - next_time > timedelta(hours=12)
            ):
                day -= timedelta(days=1)
                when -= timedelta(days=1)
            next_time = when
            event = _EVENT.fullmatch(line, clock.end()) or _LOGIN.fullmatch(
                line, clock.end()
            )
            if horizon and event is None:
                event = _HORIZON_EVENT.fullmatch(line, clock.end())
            player = (
                pumpkin_event[3].casefold()
                if pumpkin_event
                else event[1].casefold()
                if event
                else None
            )
            if player in names and when <= now and when > latest.get(player, oldest):
                latest[player] = when
    return latest


def snapshot(config, names, *, credential, command, selected):
    """Read each allowlisted console once and find connection times for the requested names."""
    result = Presence()
    normalized = {name.casefold() for name in names}
    now = datetime.now(UTC)
    for server, root in config.servers.items():
        try:
            endpoint, password = credential(config, server)
            result.online[server] = player_roster(endpoint, password, command)
        except KeyError, OSError, RuntimeError, ValueError:
            result.unavailable.add(server)
        if not normalized:
            continue
        try:
            previous = _events(
                root,
                normalized,
                now,
                pumpkin=is_pumpkin(config.game_consoles.get(server)),
                horizon=is_horizon(config.game_consoles.get(server)),
            )
        except OSError, EOFError, ValueError:
            continue
        for name, when in previous.items():
            existing = result.last_seen.get(name)
            if (
                existing is None
                or when > existing[0]
                or (when == existing[0] and server == selected)
            ):
                result.last_seen[name] = (when, server)
    return result
