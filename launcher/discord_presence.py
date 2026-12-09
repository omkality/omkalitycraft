"""Publish game activity to the optional local Discord desktop client."""

import asyncio
import json
import os
import re
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from struct import Struct
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool

from launcher.game_presence import GameActivity
from launcher.update.update_sources import GITHUB_RELEASE_PAGE

APPLICATION_ID = "1576877479401099334"
_HEADER = Struct("<II")
_MAX_PAYLOAD = 64 * 1024
_HANDSHAKE, _FRAME, _CLOSE, _PING, _PONG = range(5)
_HANDSHAKE_SECONDS = 5
_RETRY_SECONDS = 10
_UPDATE_SECONDS = 5
_ARTWORK_URL = (
    "https://raw.githubusercontent.com/omkality/omkalitycraft/"
    "0b8cd65b62c1e526bd30801b2f4114a8a0229faf/launcher/assets/"
)
_SERVERS = {
    "dj2": ("DJ2", "dj2.png"),
    "cte2": ("CTE2", "cte2.png"),
    "horizon": ("Horizon", "branding/horizon.png"),
    "pumpkin": ("Pumpkin", "branding/pumpkin.png"),
}
_LAUNCHER = GameActivity("В лаунчере")


def _endpoints() -> list[str]:
    names = [f"discord-ipc-{index}" for index in range(10)]
    if os.name == "nt":
        return [rf"\\.\pipe\{name}" for name in names]
    roots = [os.getenv(key) for key in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP")]
    directories = dict.fromkeys(
        Path(path) for path in [*roots, "/tmp"] if path and Path(path).is_absolute()
    )
    return [
        str(directory / name)
        for directory in directories
        for name in names
        if (directory / name).is_socket()
    ]


async def _connect(endpoint: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    if os.name != "nt":
        return await asyncio.open_unix_connection(endpoint)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    transport, _ = await loop.create_pipe_connection(lambda: protocol, endpoint)
    return reader, asyncio.StreamWriter(transport, protocol, reader, loop)


async def _send(writer: asyncio.StreamWriter, opcode: int, body: bytes) -> None:
    writer.write(_HEADER.pack(opcode, len(body)) + body)
    await writer.drain()


async def _receive(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    opcode, size = _HEADER.unpack(await reader.readexactly(_HEADER.size))
    if size > _MAX_PAYLOAD:
        raise ValueError("Oversize Discord IPC frame")
    return opcode, await reader.readexactly(size)


def _json(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class _Session(QRunnable):
    def __init__(
        self,
        pid: int,
        client_id: str,
        version: str,
        stopped: Event,
        current: Callable[[], GameActivity],
    ) -> None:
        super().__init__()
        self.pid, self.client_id, self.stopped = pid, client_id, stopped
        self.current = current
        release = (
            f"tag/launcher-v{version}"
            if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
            else "latest"
        )
        self.base_activity = {
            "type": 0,
            "buttons": [
                {"label": "Скачать лаунчер", "url": f"{GITHUB_RELEASE_PAGE}/{release}"}
            ],
        }

    def _activity(self, state: GameActivity) -> dict:
        activity = {**self.base_activity, "details": state.text}
        if state.server is not None and state.server in _SERVERS:
            name, path = _SERVERS[state.server]
            activity["details"] = f"В игре · {name}"
            activity["assets"] = {
                "large_image": _ARTWORK_URL + path,
                "large_text": name,
            }
        return activity

    async def _set_activity(
        self, writer: asyncio.StreamWriter, activity: dict | None
    ) -> None:
        await _send(
            writer,
            _FRAME,
            _json(
                {
                    "cmd": "SET_ACTIVITY",
                    "args": {"pid": self.pid, "activity": activity},
                    "nonce": uuid4().hex,
                }
            ),
        )

    async def _report(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        publisher = None
        try:
            async with asyncio.timeout(_HANDSHAKE_SECONDS) as handshake:
                await _send(
                    writer, _HANDSHAKE, _json({"v": 1, "client_id": self.client_id})
                )
                while not self.stopped.is_set():
                    opcode, body = await _receive(reader)
                    if opcode == _CLOSE:
                        return
                    if opcode == _PING:
                        await _send(writer, _PONG, body)
                    elif publisher is None and opcode == _FRAME:
                        message = json.loads(body)
                        if (
                            isinstance(message, dict)
                            and message.get("cmd") == "DISPATCH"
                            and message.get("evt") == "READY"
                            and not self.stopped.is_set()
                        ):
                            state = self.current()
                            await self._set_activity(writer, self._activity(state))
                            handshake.reschedule(None)
                            publisher = asyncio.create_task(
                                self._publish(writer, state)
                            )
        finally:
            if publisher is not None:
                publisher.cancel()
                with suppress(asyncio.CancelledError, OSError):
                    await publisher
                if not writer.is_closing():
                    with suppress(OSError):
                        async with asyncio.timeout(0.3):
                            await self._set_activity(writer, None)

    async def _publish(
        self, writer: asyncio.StreamWriter, previous: GameActivity
    ) -> None:
        while not self.stopped.is_set():
            await asyncio.sleep(_UPDATE_SECONDS)
            current = self.current()
            if current != previous and not self.stopped.is_set():
                await self._set_activity(writer, self._activity(current))
                previous = current

    async def _connect_and_report(self) -> None:
        while not self.stopped.is_set():
            for endpoint in _endpoints():
                try:
                    async with asyncio.timeout(0.5):
                        reader, writer = await _connect(endpoint)
                except OSError:
                    continue
                try:
                    await self._report(reader, writer)
                except EOFError, OSError, ValueError, RecursionError:
                    pass
                finally:
                    writer.close()
                    with suppress(OSError):
                        async with asyncio.timeout(0.3):
                            await writer.wait_closed()
            await asyncio.sleep(_RETRY_SECONDS)

    async def _while_playing(self) -> None:
        task = asyncio.create_task(self._connect_and_report())
        while not self.stopped.is_set() and not task.done():
            await asyncio.sleep(0.1)
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    def run(self) -> None:
        """Run async local I/O without blocking Qt or game launch."""
        asyncio.run(self._while_playing())


class DiscordPresence:
    """Own the IPC session for either the launcher or its active game."""

    def __init__(self, parent: QObject, client_id: str, version: str) -> None:
        self.client_id, self.version = client_id, version
        self._pool = QThreadPool(parent)
        self._pool.setMaxThreadCount(1)
        self._stopped: Event | None = None
        parent.destroyed.connect(self.stop)

    def start(
        self, pid: int, current: Callable[[], GameActivity] | None = None
    ) -> None:
        """Publish launcher presence or sample the status of the game with this PID."""
        self.stop()
        self._stopped = Event()
        self._pool.start(
            _Session(
                pid,
                self.client_id,
                self.version,
                self._stopped,
                current if current is not None else lambda: _LAUNCHER,
            )
        )

    def stop(self) -> None:
        """Cancel reconnection and clear the current presence."""
        if self._stopped is not None:
            self._stopped.set()
            self._stopped = None
