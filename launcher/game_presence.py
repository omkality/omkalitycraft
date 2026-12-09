"""Translate game lifecycle events into a small, private Discord activity state."""

import re
import time
from dataclasses import dataclass
from ipaddress import ip_address
from threading import Lock
from urllib.parse import urlsplit

import psutil

from launcher.horizon_profile import HORIZON
from launcher.pack.client_policy import ClientDefaults
from launcher.releases import Release

_JAVA_LINE = re.compile(
    r"^\[[^\]\r\n]{1,48}\] \[(?P<thread>[^\]/]{1,64})/(?:INFO|WARN|ERROR)\]"
    r"(?: \[[^\]\r\n]{1,180}\])?: (?P<text>[^\r\n]+)$"
)
_CONNECT = re.compile(r"Connecting to ([a-zA-Z0-9.\[\]:_-]{1,253}), ([0-9]{1,5})$")
_ADVANCEMENTS = re.compile(r"Loaded [0-9]+ advancements$")
_STARTING = "Запускает Minecraft"
_MENU = "В меню Minecraft"
_CONNECTING = "Подключается к серверу"
_SOLO = "В одиночном мире"
_REMOTE = "Играет на другом сервере"
_ON_SERVER = "Играет на сервере OmkalityCraft"
_HORIZON_STATES = {
    "menu": _MENU,
    "connecting": _CONNECTING,
    "solo": _SOLO,
    "project": _ON_SERVER,
    "remote": _REMOTE,
}


@dataclass(frozen=True)
class GameActivity:
    """Public activity text plus the known server identity, when confirmed."""

    text: str
    server: str | None = None


class GamePresence:
    """Read lifecycle messages and recognize addresses from the signed release."""

    def __init__(self, release: Release | None = None) -> None:
        self._native = release is not None and release.pack_id == HORIZON.id
        self._known: dict[tuple[str, int], str] = {}
        if release is not None and not self._native:
            defaults = ClientDefaults.parse(release.launch.get("client_defaults", {}))
            for entry in defaults.servers:
                address = urlsplit("//" + entry.address)
                if address.hostname is not None:
                    self._known[address.hostname, address.port or 25565] = entry.id
        self._lock = Lock()
        self._current = GameActivity(_STARTING)
        self._peer: tuple[str, int] | None = None
        self._connecting_since = 0.0

    def observe(self, line: str) -> None:
        """Consume one complete client log line without exposing its contents."""
        line = line.rstrip("\r\n")
        with self._lock:
            if self._native:
                self._observe_horizon(line)
            else:
                self._observe_java(line)

    def _observe_horizon(self, line: str) -> None:
        if line.startswith("OmkalityCraft presence: "):
            key = line.removeprefix("OmkalityCraft presence: ")
            if key in _HORIZON_STATES:
                self._current = GameActivity(
                    _HORIZON_STATES[key], HORIZON.id if key == "project" else None
                )
        elif line.startswith(
            ("Horizon: disconnected:", "Horizon: could not join server:")
        ):
            self._current = GameActivity(_MENU)
        elif (
            line.startswith("Horizon: first frame ") and self._current.text == _STARTING
        ):
            self._current = GameActivity("В клиенте Horizon")

    def _observe_java(self, line: str) -> None:
        message = _JAVA_LINE.fullmatch(line)
        if not message:
            return
        thread, text = message["thread"], message["text"]
        if thread in {"Render thread", "Client thread"}:
            if target := _CONNECT.fullmatch(text):
                self._peer = (target[1].strip("[]").lower(), int(target[2]))
                self._connecting_since = time.monotonic()
                self._current = GameActivity(_CONNECTING)
            elif self._peer is not None and _ADVANCEMENTS.fullmatch(text):
                server = self._known.get(self._peer)
                self._current = GameActivity(_ON_SERVER if server else _REMOTE, server)
        if (
            text in {"Sound engine started", "Sound engine started."}
            and thread in {"Render thread", "Client thread", "Sound Library Loader"}
            and self._current.text == _STARTING
        ):
            self._current = GameActivity(_MENU)
        elif text in {
            "Client disconnected from server",
            "Cleared cached client data! Disconnected from server.",
        } or (thread == "Server thread" and text == "Stopping server"):
            self._peer = None
            self._current = GameActivity(_MENU)
        elif thread == "Server thread" and text.startswith(
            "Starting integrated minecraft server "
        ):
            self._peer = None
            self._current = GameActivity(_SOLO)

    def activity(self, pid: int) -> GameActivity:
        """Report current state, including silent TCP disconnects on Java clients."""
        with self._lock:
            current, peer, since = self._current, self._peer, self._connecting_since
        if peer is None or (
            current.text == _CONNECTING and time.monotonic() - since < 15
        ):
            return current
        try:
            address = ip_address(peer[0])
            addresses = {address}
            if address.version == 4:
                addresses.add(ip_address(f"::ffff:{address}"))
            connected = any(
                row.status == psutil.CONN_ESTABLISHED
                and row.raddr
                and row.raddr.port == peer[1]
                and ip_address(row.raddr.ip) in addresses
                for row in psutil.Process(pid).net_connections(kind="tcp")
            )
        except psutil.Error, OSError, ValueError:
            return current
        with self._lock:
            if not connected and self._current is current:
                self._peer = None
                self._current = GameActivity(_MENU)
            return self._current
