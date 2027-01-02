"""Restricted loopback RCON for Forge console and recovery operations."""

import json
import re
import socket
import struct
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

GAME_COMMANDS = frozenset({"list uuids", "forge tps", "save-all flush"})

BACKUP_CHAT = {
    "started": "say Начинается резервное копирование мира.",
    "complete": "say Резервная копия мира сохранена.",
    "failed": "say Резервное копирование мира не удалось.",
}
FORGE_ACTIONS = {
    *GAME_COMMANDS,
    *BACKUP_CHAT.values(),
    "simplebackups backup start",
    "kubejs reload server_scripts",
}
MAINTENANCE_READS = {"list omk-maintenance probe", "list omk-maintenance operators"}
MAINTENANCE_WARN = (
    r"list omk-maintenance warn [a-f0-9]{32} [a-f0-9]{32} "
    r"(?:[1-9][0-9]{0,2}|[12][0-9]{3}|3[0-5][0-9]{2}|3600)"
)
FORGE_KICK = re.compile(r"kick [A-Za-z0-9_]{1,16} [^\x00-\x1f\x7f§]{1,128}")


GAMEPLAY_ADAPTERS = frozenset({"omk-core112-rcon-v1", "forge120-rcon-v1"})
# Keep lifecycle, privilege changes and command runners in the dedicated owner actions.
GAMEPLAY_COMMANDS = frozenset(
    {
        "clear",
        "difficulty",
        "effect",
        "enchant",
        "experience",
        "fill",
        "gamemode",
        "gamerule",
        "give",
        "help",
        "item",
        "kill",
        "list",
        "locate",
        "particle",
        "playsound",
        "replaceitem",
        "say",
        "scoreboard",
        "seed",
        "setblock",
        "spawnpoint",
        "stopsound",
        "summon",
        "teleport",
        "tellraw",
        "time",
        "title",
        "tp",
        "weather",
        "xp",
    }
)


class ConsoleError(RuntimeError):
    """Report that a recovery console operation failed its checks."""

    pass


class _HandshakeClosed(ConsoleError):
    """The peer disconnected before the first byte of its authentication reply."""


_DISCONNECTED = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


@dataclass(frozen=True)
class ConsoleConfig:
    """Describe the console connection and timing used by the recovery fixture."""

    port: int
    credential_file: str | None = None
    host: str = "127.0.0.1"
    adapter: str = "omk-core112-rcon-v1"

    def __post_init__(self):
        if (
            self.host != "127.0.0.1"
            or self.adapter
            not in {
                "omk-core112-rcon-v1",
                "forge120-rcon-v1",
                "pumpkin-msmp-v1",
                "horizon-http-v1",
            }
            or type(self.port) is not int
            or not 1024 <= self.port <= 65535
            or (
                self.credential_file is not None
                if self.adapter == "horizon-http-v1"
                else not isinstance(self.credential_file, str)
                or not self.credential_file
            )
        ):
            raise ConsoleError("Invalid loopback recovery console configuration")


def _packet(number, kind, text):
    body = struct.pack("<ii", number, kind) + text.encode("utf-8") + b"\0\0"
    if len(body) > 4096:
        raise ConsoleError("Recovery console request too large")
    return struct.pack("<i", len(body)) + body


def _read(stream, size, deadline, *, first=False):
    value = bytearray()
    while len(value) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ConsoleError("Recovery console response timed out")
        stream.settimeout(remaining)
        try:
            chunk = stream.recv(size - len(value))
        except _DISCONNECTED:
            if first and not value:
                raise _HandshakeClosed(
                    "RCON disconnected before login response"
                ) from None
            raise
        if not chunk:
            if first and not value:
                raise _HandshakeClosed("RCON closed before login response")
            raise ConsoleError("Recovery console closed its connection")
        value.extend(chunk)
    return bytes(value)


def _receive(stream, deadline, *, first=False):
    size = struct.unpack("<i", _read(stream, 4, deadline, first=first))[0]
    if not 10 <= size <= 4096:
        raise ConsoleError("Invalid recovery console frame size")
    body = _read(stream, size, deadline)
    if body[-2:] != b"\0\0":
        raise ConsoleError("Invalid recovery console frame ending")
    number, kind = struct.unpack("<ii", body[:8])
    return number, kind, body[8:-2].decode("utf-8", errors="strict")


def normalize_game_command(line: str | None) -> str:
    """Validate a single vanilla gameplay command before any owner dispatch."""
    if not isinstance(line, str) or not line.isprintable() or len(line.encode()) > 1024:
        raise ValueError("Invalid gameplay command line")
    text = line.strip().removeprefix("/")
    name = text.partition(" ")[0].removeprefix("minecraft:")
    if name not in GAMEPLAY_COMMANDS:
        raise ValueError("Unsupported gameplay command")
    return text


def owner_game_command(config: ConsoleConfig, password: str, line: str) -> str:
    """Send one confirmed gameplay command over a private Forge RCON endpoint."""
    if config.adapter not in GAMEPLAY_ADAPTERS:
        raise ConsoleError("Gameplay console is unavailable for this adapter")
    return _exchange(config, password, normalize_game_command(line), timeout=12)


def command(config, password, text, *, timeout=8):
    # Fixed owner operations only; no arbitrary RCON text or player message.
    if config.adapter == "forge120-rcon-v1":
        if (
            text not in FORGE_ACTIONS
            and text != "worldborder get"
            and FORGE_KICK.fullmatch(text) is None
            and re.fullmatch(r"worldborder set [1-9][0-9]{0,7}", text) is None
            and re.fullmatch(
                r"execute in [a-z0-9_.-]+:[a-z0-9_./-]+ run time query gametime", text
            )
            is None
        ):
            raise ConsoleError("Unsupported Forge 1.20 console command")
    elif config.adapter != "omk-core112-rcon-v1" or (
        text
        not in {
            *GAME_COMMANDS,
            *BACKUP_CHAT.values(),
            "list omk-recovery version",
            *MAINTENANCE_READS,
            "list omk-moderation project",
        }
        and not any(
            re.fullmatch(pattern, text)
            for pattern in (
                r"list omk-moderation lookup-ban [a-f0-9]{32} [A-Za-z0-9_]{1,16}",
                r"list omk-moderation (?:kick|ban|mute|unban) [a-f0-9]{32} [a-f0-9-]{36} "
                r"[A-Za-z0-9_]{1,16} (?:0|[1-9][0-9]{0,7}) [A-Za-z0-9_-]{1,684} v1",
                r"list omk-recovery (?:inspect|drain) [a-f0-9-]{36} [A-Za-z0-9_]{3,16}",
                MAINTENANCE_WARN,
            )
        )
    ):
        raise ConsoleError("Unsupported recovery console command")
    return _exchange(config, password, text, timeout=timeout)


def _authenticate(stream, password, deadline):
    try:
        stream.sendall(_packet(1, 3, password))
    except _DISCONNECTED:
        raise _HandshakeClosed("RCON disconnected during login") from None
    for index in range(3):
        number, kind, _ = _receive(stream, deadline, first=index == 0)
        if number == -1:
            raise ConsoleError("Recovery console authentication failed")
        if number == 1 and kind == 2:
            return
    raise ConsoleError("Invalid recovery console authentication response")


@contextmanager
def _session(config, password, text, deadline) -> Generator[socket.socket]:
    address = (config.host, config.port)
    notice = text in BACKUP_CHAT.values()
    retry_login = config.adapter == "omk-core112-rcon-v1" and (
        notice
        or text in {"save-all flush", "list uuids"}
        or text in MAINTENANCE_READS
        or re.fullmatch(MAINTENANCE_WARN, text) is not None
    )
    for attempt in range(2):
        try:
            connection = socket.create_connection(address, timeout=3)
        except ConnectionRefusedError, ConnectionResetError, TimeoutError:
            if not notice or attempt or deadline - time.monotonic() < 3.5:
                raise
        else:
            with connection as stream:
                try:
                    _authenticate(stream, password, deadline)
                except _HandshakeClosed as error:
                    # The 1.12 RCON worker can exit at startup before reading input.
                    if not retry_login or attempt or deadline - time.monotonic() < 3.5:
                        raise ConsoleError(str(error)) from None
                    print(
                        "DJ2 RCON disconnected before command, reconnecting once",
                        file=sys.stderr,
                    )
                else:
                    # The caller sends the command outside both retry handlers.
                    yield stream
                    return
        time.sleep(0.25)


def _exchange(config, password, text, *, timeout):
    if (
        not isinstance(password, str)
        or not 16 <= len(password) <= 1024
        or "\0" in password
    ):
        raise ConsoleError("Invalid recovery console credential")
    deadline = time.monotonic() + timeout
    with _session(config, password, text, deadline) as stream:
        # A second read-only command marks the end of a possibly split response.
        # Older Minecraft RCON reads one request at a time; do not pipeline requests
        # into the same TCP write. Wait for the first response before the delimiter.
        stream.sendall(_packet(2, 2, text))
        number, kind, body = _receive(stream, deadline)
        if number != 2 or kind != 0:
            raise ConsoleError("Invalid recovery console response identity")
        output = [body]
        stream.sendall(_packet(3, 2, "list uuids"))
        for _ in range(32):
            number, kind, body = _receive(stream, deadline)
            if number == 3 and kind == 0:
                return "".join(output)
            if number != 2 or kind != 0:
                raise ConsoleError("Invalid recovery console response identity")
            output.append(body)
        raise ConsoleError("Recovery console response exceeded its limit")


def online_players(text):
    match = re.fullmatch(
        r"There are (\d+)(?:/| of a max of )(\d+) players online:\s*(.*)",
        text.strip(),
        re.S,
    )
    if not match or not 0 <= int(match[1]) <= int(match[2]) <= 10000:
        raise ConsoleError("Unrecognized server player inventory")
    values = [] if not match[3] else match[3].split(", ")
    result = {}
    for value in values:
        player = re.fullmatch(r"([A-Za-z0-9_]{1,16}) \(([a-fA-F0-9-]{36})\)", value)
        if not player:
            raise ConsoleError("Invalid server player identity")
        identity = str(UUID(player[2]))
        if identity in result:
            raise ConsoleError("Duplicate server player identity")
        result[identity] = player[1]
    if len(result) != int(match[1]):
        raise ConsoleError("Incomplete server player inventory")
    return result


class RecoveryConsole:
    """Query and control the owned game server for recovery tests."""

    def __init__(self, config, password):
        self.config, self.password = config, password

    def online(self):
        """Read the players currently connected to the fixture server."""
        return online_players(command(self.config, self.password, "list uuids"))

    def _recovery(self, suffix):
        output = command(self.config, self.password, "list omk-recovery " + suffix)
        if not output.startswith("OMK_RECOVERY_V1 "):
            raise ConsoleError("Server lacks the required account recovery adapter")
        try:
            value = json.loads(output[len("OMK_RECOVERY_V1 ") :])
        except ValueError:
            raise ConsoleError("Invalid account recovery adapter response") from None
        if (
            not isinstance(value, dict)
            or type(value.get("schema")) is not int
            or value.get("schema") != 1
        ):
            raise ConsoleError("Invalid account recovery adapter schema")
        return value

    def ready(self):
        """Check that the fixture game console responds to commands."""
        if self._recovery("version") != {"schema": 1, "pending": True}:
            raise ConsoleError("Server adapter does not cover pending connections")

    def _counts(self, action, identity, name):
        identity = str(UUID(identity))
        value = self._recovery(f"{action} {identity} {name}")
        if set(value) != {"schema", "active", "pending"} or any(
            type(value[k]) is not int or not 0 <= value[k] <= 10000
            for k in ("active", "pending")
        ):
            raise ConsoleError("Invalid account connection counts")
        return value["active"] + value["pending"]

    def remaining(self, players):
        """Report the available time before the current deadline."""
        return sum(
            self._counts("inspect", identity, name)
            for identity, name in players.items()
        )

    def disconnect(self, players):
        """Disconnect the selected player from the owned game server."""
        for identity, name in players.items():
            self._counts("drain", identity, name)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if not self.remaining(players):
                return
            time.sleep(0.2)
        raise ConsoleError("Account still has an active or pending game connection")
