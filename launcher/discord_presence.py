"""Publish game activity to the optional local Discord desktop client."""

import json
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path
from struct import Struct
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool
from PySide6.QtNetwork import QLocalSocket

from launcher.update.update_sources import GITHUB_RELEASE_PAGE

APPLICATION_ID = "1576877479401099334"
_HEADER = Struct("<II")
_MAX_PAYLOAD = 64 * 1024
_HANDSHAKE, _FRAME, _CLOSE, _PING, _PONG = range(5)
_CONNECTED = QLocalSocket.LocalSocketState.ConnectedState
_HANDSHAKE_SECONDS = 5
_RETRY_SECONDS = 10


def _endpoints() -> list[str]:
    names = [f"discord-ipc-{index}" for index in range(10)]
    if os.name == "nt":
        return names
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


def _send(socket: QLocalSocket, opcode: int, body: bytes) -> None:
    socket.write(_HEADER.pack(opcode, len(body)) + body)
    socket.flush()
    if socket.bytesToWrite():
        socket.waitForBytesWritten(200)


def _frames(buffer: bytearray) -> Iterator[tuple[int, bytes]]:
    while len(buffer) >= _HEADER.size:
        opcode, size = _HEADER.unpack_from(buffer)
        if size > _MAX_PAYLOAD:
            raise ValueError("Oversize Discord IPC frame")
        end = _HEADER.size + size
        if len(buffer) < end:
            return
        body = bytes(buffer[_HEADER.size : end])
        del buffer[:end]
        yield opcode, body


def _json(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class _Session(QRunnable):
    def __init__(self, pid: int, client_id: str, version: str, stopped: Event) -> None:
        super().__init__()
        self.pid, self.client_id, self.stopped = pid, client_id, stopped
        release = (
            f"tag/launcher-v{version}"
            if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
            else "latest"
        )
        self.activity = {
            "type": 0,
            "buttons": [
                {"label": "Скачать лаунчер", "url": f"{GITHUB_RELEASE_PAGE}/{release}"}
            ],
        }

    def _set_activity(self, socket: QLocalSocket, activity: dict | None) -> None:
        _send(
            socket,
            _FRAME,
            _json(
                {
                    "cmd": "SET_ACTIVITY",
                    "args": {"pid": self.pid, "activity": activity},
                    "nonce": uuid4().hex,
                }
            ),
        )

    def _report(self, socket: QLocalSocket) -> None:
        _send(socket, _HANDSHAKE, _json({"v": 1, "client_id": self.client_id}))
        ready = False
        deadline = time.monotonic() + _HANDSHAKE_SECONDS
        buffer = bytearray()
        try:
            while not self.stopped.is_set() and socket.state() == _CONNECTED:
                if not ready and time.monotonic() >= deadline:
                    return
                if not socket.bytesAvailable() and not socket.waitForReadyRead(200):
                    continue
                buffer.extend(socket.readAll().data())
                for opcode, body in _frames(buffer):
                    if opcode == _CLOSE:
                        return
                    if opcode == _PING:
                        _send(socket, _PONG, body)
                    elif not ready and opcode == _FRAME:
                        message = json.loads(body)
                        if (
                            isinstance(message, dict)
                            and message.get("cmd") == "DISPATCH"
                            and message.get("evt") == "READY"
                        ):
                            if self.stopped.is_set():
                                return
                            self._set_activity(socket, self.activity)
                            ready = True
        except ValueError, RecursionError:
            return
        finally:
            if ready and socket.state() == _CONNECTED:
                self._set_activity(socket, None)

    def run(self) -> None:
        """Probe and talk to Discord on a worker so launch stays independent of IPC."""
        while not self.stopped.is_set():
            for endpoint in _endpoints():
                if self.stopped.is_set():
                    return
                socket = QLocalSocket()
                socket.setReadBufferSize(_MAX_PAYLOAD + _HEADER.size)
                socket.connectToServer(endpoint)
                if socket.state() == _CONNECTED or socket.waitForConnected(200):
                    self._report(socket)
                socket.abort()
            self.stopped.wait(_RETRY_SECONDS)


class DiscordPresence:
    """Own optional worker sessions for Java processes started by the launcher."""

    def __init__(self, parent: QObject, client_id: str, version: str) -> None:
        self.client_id, self.version = client_id, version
        self._pool = QThreadPool(parent)
        self._pool.setMaxThreadCount(1)
        self._stopped: Event | None = None
        parent.destroyed.connect(self.stop)

    def start(self, pid: int) -> None:
        """Publish while the current game process is running."""
        self.stop()
        self._stopped = Event()
        self._pool.start(_Session(pid, self.client_id, self.version, self._stopped))

    def stop(self) -> None:
        """Cancel reconnection and clear the current game's presence."""
        if self._stopped is not None:
            self._stopped.set()
            self._stopped = None
