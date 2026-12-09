"""A local Discord IPC peer using a real native socket or named pipe."""

import json
import os
from pathlib import Path
from struct import Struct
from uuid import uuid4

import pytest
from PySide6.QtCore import QDir
from PySide6.QtNetwork import QLocalServer

_HEADER = Struct("<II")


class LocalDiscord:
    """Let tests control the Discord handshake and inspect exact outbound frames."""

    def __init__(self) -> None:
        self.server = QLocalServer()
        self.name = "omk-discord-test-" + uuid4().hex[:12]
        self.endpoint = (
            rf"\\.\pipe\{self.name}"
            if os.name == "nt"
            else str(Path(QDir.tempPath()) / self.name)
        )
        self.server.newConnection.connect(self._accept)
        self.connection = None
        self.frames = []
        self._buffer = bytearray()

    def listen(self) -> None:
        assert self.server.listen(self.name)

    def _accept(self) -> None:
        self.connection = self.server.nextPendingConnection()
        self._buffer.clear()
        self.connection.readyRead.connect(self._read)
        self._read()

    def _read(self) -> None:
        self._buffer.extend(self.connection.readAll().data())
        while len(self._buffer) >= _HEADER.size:
            opcode, size = _HEADER.unpack_from(self._buffer)
            end = _HEADER.size + size
            if len(self._buffer) < end:
                return
            self.frames.append((opcode, bytes(self._buffer[_HEADER.size : end])))
            del self._buffer[:end]

    def send(self, frame: bytes) -> None:
        self.connection.write(frame)
        self.connection.flush()

    def ready(self) -> bytes:
        payload = b'{"cmd":"DISPATCH","evt":"READY","data":{}}'
        return _HEADER.pack(1, len(payload)) + payload

    @property
    def activities(self) -> list[dict]:
        """Read the client's activity requests without requiring Discord credentials."""
        return [
            json.loads(payload)["args"]
            for opcode, payload in self.frames
            if opcode == 1 and json.loads(payload).get("cmd") == "SET_ACTIVITY"
        ]


@pytest.fixture
def local_discord(qtbot, monkeypatch):
    peer = LocalDiscord()
    monkeypatch.setattr("launcher.discord_presence._endpoints", lambda: [peer.endpoint])
    # The simulated peer sends its reply after several assertions in the GUI thread.
    monkeypatch.setattr("launcher.discord_presence._HANDSHAKE_SECONDS", 30)
    monkeypatch.setattr("launcher.discord_presence._RETRY_SECONDS", 0.05)
    monkeypatch.setattr("launcher.discord_presence._UPDATE_SECONDS", 0.05)
    yield peer
    if peer.connection is not None:
        peer.connection.abort()
    peer.server.close()
