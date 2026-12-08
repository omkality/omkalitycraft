"""Tiny world archives produced by the native and managed backup formats."""

import hashlib
import io
import os
import socketserver
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from omk.owner import hourly_backups
from omk.owner.export_files import backup_file
from omk.owner.telegram.socket_panel import SocketPanel, _line, serve_request

WORLD_DATA = b"synthetic immutable world"
WORLD_MEMBER = "world/level.dat"


@pytest.fixture(name="world_backup")
def world_backup_fixture(tmp_path, monkeypatch, server):
    """Provide an actual exported archive and its private operator settings."""
    root = tmp_path.resolve()
    private = root / ".omk-admin"
    private.mkdir(mode=0o700)
    config = SimpleNamespace(
        private=private,
        servers={server: root},
        game_consoles={"cte2": object()} if server == "cte2" else {},
    )
    if server == "cte2":
        directory = root / "simplebackups"
        directory.mkdir()
        archive = directory / "world_test.zip"
    else:
        archive = root / "input.zip"

    with ZipFile(archive, "w") as archive_file:
        archive_file.writestr(WORLD_MEMBER, WORLD_DATA)

    if server == "dj2":
        folder = hourly_backups._path(config, server)
        folder.mkdir(parents=True)
        monkeypatch.setattr(
            hourly_backups, "POLICY", replace(hourly_backups.POLICY, reserve_bytes=1)
        )
        store = hourly_backups._store(folder, create=True)
        manifest = {
            WORLD_MEMBER: {
                "bytes": len(WORLD_DATA),
                "sha256": hashlib.sha256(WORLD_DATA).hexdigest(),
            }
        }
        receipt = store.publish(archive, manifest)
        archive = store.root / receipt["id"] / "archive.zip"
    return config, archive


@pytest.fixture
def backup_broker(world_backup, monkeypatch):
    """Use the Unix broker on POSIX and exercise its wire format on Windows."""
    config, _ = world_backup
    backend = SimpleNamespace(download=lambda _, *args: backup_file(config, *args))
    if os.name == "nt":
        client = SocketPanel(None)

        @contextmanager
        def stream(operation, args, kw):
            output = io.BytesIO()
            request = _line({"operation": operation, "args": list(args), "kwargs": kw})
            serve_request(backend, io.BytesIO(request), output)
            output.seek(0)
            yield output

        monkeypatch.setattr(client, "_stream", stream)
        yield client
        return

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            serve_request(backend, self.rfile, self.wfile)

    with tempfile.TemporaryDirectory(prefix="omk-broker-") as directory:
        path = Path(directory) / "broker.sock"
        with socketserver.UnixStreamServer(str(path), Handler) as server:
            path.chmod(0o600)
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
            thread.start()
            try:
                yield SocketPanel(path)
            finally:
                server.shutdown()
                thread.join()
