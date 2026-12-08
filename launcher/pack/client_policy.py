"""Small signed client defaults, independent of game-version UI code."""

import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

JOURNEYMAP_PREFERENCES_CONFIGS = frozenset(
    {
        "journeymap/config/5.7/journeymap.core.config",
        "journeymap/config/5.7/journeymap.waypoint.config",
    }
)


@dataclass(frozen=True)
class DefaultServer:
    """Describe a server entry installed into a new client profile."""

    id: str
    name: str
    address: str


@dataclass(frozen=True)
class InitialConfig:
    """Describe a signed config file used to initialize a writable game setting."""

    path: str
    content: dict


def _initial_options(raw: dict) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, dict) or set(raw) - {
        "bobView",
        "gamma",
        "autoJump",
        "guiScale",
        "fov",
    }:
        raise ValueError("Unsupported initial game options")
    for key, value in raw.items():
        valid = (
            (key in {"bobView", "autoJump"} and type(value) is bool)
            or (key == "gamma" and type(value) in {int, float} and 0 <= value <= 1)
            or (key == "guiScale" and type(value) is int and 0 <= value <= 3)
            or (key == "fov" and type(value) in {int, float} and -1 <= value <= 1)
        )
        if not valid:
            raise ValueError("Invalid initial game option value")
    return tuple((key, str(value).lower()) for key, value in raw.items())


def _initial_configs(raw: list) -> tuple[InitialConfig, ...]:
    # Only initialize personal JSON preferences. Map and waypoint data belong to the player.
    if not isinstance(raw, list) or len(raw) > 8:
        raise ValueError("Invalid initial configs")
    configs = tuple(InitialConfig(**entry) for entry in raw)
    if len({entry.path for entry in configs}) != len(configs):
        raise ValueError("Duplicate initial config")
    for entry in configs:
        if (
            not isinstance(entry.path, str)
            or (
                entry.path not in JOURNEYMAP_PREFERENCES_CONFIGS
                and not re.fullmatch(
                    r"journeymap/config/5\.7/journeymap\.(minimap2?|fullmap)\.config",
                    entry.path,
                )
            )
            or not isinstance(entry.content, dict)
            or len(entry.content) > 100
            or any(
                not isinstance(key, str)
                or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", key)
                or type(value) not in {str, bool, int}
                for key, value in entry.content.items()
            )
            or len(json.dumps(entry.content).encode()) > 16384
        ):
            raise ValueError("Unsupported initial config")
    return configs


@dataclass(frozen=True)
class ClientDefaults:
    """Hold the optional initial settings carried by a signed pack manifest."""

    resourcepacks: tuple[str, ...] = ()
    language: str | None = None
    unicode_font: bool | None = None
    servers: tuple[DefaultServer, ...] = ()
    initial_configs: tuple[InitialConfig, ...] = ()
    initial_keybindings: tuple[tuple[str, int], ...] = ()
    initial_options: tuple[tuple[str, str], ...] = ()

    @classmethod
    def parse(cls, value: dict) -> ClientDefaults:
        """Validate and decode the initial settings before they reach the instance."""
        if not isinstance(value, dict) or set(value) - {
            "required_resourcepacks",
            "language",
            "force_unicode_font",
            "servers",
            "initial_configs",
            "initial_keybindings",
            "initial_options",
        }:
            raise ValueError("Invalid client defaults")
        packs = value.get("required_resourcepacks", [])
        if (
            not isinstance(packs, list)
            or len(packs) > 8
            or any(
                not isinstance(name, str)
                or not re.fullmatch(r"[A-Za-z0-9 _.-]{1,100}", name)
                or name in {".", ".."}
                or name.rstrip(". ") != name
                for name in packs
            )
        ):
            raise ValueError("Invalid resource pack names")
        language = value.get("language")
        if language is not None and not re.fullmatch(
            r"[a-z]{2,3}_[a-z]{2,3}", language
        ):
            raise ValueError("Invalid default language")
        unicode_font = value.get("force_unicode_font")
        if unicode_font is not None and type(unicode_font) is not bool:
            raise ValueError("Invalid font setting")
        raw = value.get("servers", [])
        if not isinstance(raw, list) or len(raw) > 8:
            raise ValueError("Too many default servers")
        servers = tuple(DefaultServer(**entry) for entry in raw)
        if len({server.id for server in servers}) != len(servers):
            raise ValueError("Duplicate server ID")
        for server in servers:
            _validate_server(server)
        configs = _initial_configs(value.get("initial_configs", []))
        keys = value.get("initial_keybindings", {})
        if (
            not isinstance(keys, dict)
            or len(keys) > 64
            or any(
                not isinstance(name, str)
                or not 1 <= len(name) <= 160
                or not name.isprintable()
                or any(char in name for char in ":=")
                or type(code) is not int
                or not 0 <= code <= 255
                for name, code in keys.items()
            )
        ):
            raise ValueError("Invalid initial keybindings")
        return cls(
            tuple(packs),
            language,
            unicode_font,
            servers,
            configs,
            tuple(keys.items()),
            _initial_options(value.get("initial_options", {})),
        )


def _validate_server(server: DefaultServer) -> None:
    if (
        not re.fullmatch(r"[a-z0-9_-]{1,48}", server.id)
        or not isinstance(server.name, str)
        or not 1 <= len(server.name) <= 80
        or any(ord(c) < 32 for c in server.name)
    ):
        raise ValueError("Invalid default server")
    if (
        not isinstance(server.address, str)
        or not 1 <= len(server.address) <= 260
        or any(c.isspace() for c in server.address)
    ):
        raise ValueError("Invalid server address")
    target = urlsplit("//" + server.address)
    if (
        not target.hostname
        or target.username
        or target.password
        or target.path
        or target.query
        or target.fragment
        or (target.port is not None and not 1 <= target.port <= 65535)
    ):
        raise ValueError("Invalid server address")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+", target.hostname):
        raise ValueError("Invalid server hostname")
