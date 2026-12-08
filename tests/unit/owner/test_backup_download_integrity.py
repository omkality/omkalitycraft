"""Exercise the owner download entrypoints against synthetic world archives."""

import base64
import hashlib
import io
import json
import os
from contextlib import nullcontext
from email import policy
from email.parser import BytesParser
from errno import ENOTCONN
from http.client import HTTPConnection
from threading import Thread
from types import SimpleNamespace
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest

from omk.owner.backup_integrity import BackupIntegrityError
from omk.owner.export_files import ExportFile, backup_file
from omk.owner.panels.owner_backups import attest_native, inventory
from omk.owner.telegram import socket_panel
from omk.owner.telegram.__main__ import download
from omk.owner.telegram.downloads import Downloads, Server
from omk.owner.telegram.socket_panel import SocketPanel
from omk.owner.telegram.transport import Telegram
from tests.fixtures.unit.owner.backup_download import (  # noqa: F401
    WORLD_DATA,
    WORLD_MEMBER,
    backup_broker,
    world_backup_fixture,
)

SERVERS = ("dj2", "cte2")
__all__ = ["backup_broker"]


def test_broker_can_read_a_reply_after_its_peer_closes(monkeypatch, tmp_path):
    panel = SocketPanel(tmp_path / "owner.sock")
    socket = MagicMock()
    socket.__enter__.return_value = socket
    socket.shutdown.side_effect = OSError(ENOTCONN, "Socket is not connected")
    socket.makefile.return_value = io.BytesIO(b'{"result": {"ready": true}}\n')
    monkeypatch.setattr(panel, "_checked_socket", lambda: None)
    monkeypatch.setattr(
        socket_panel,
        "socket",
        SimpleNamespace(AF_UNIX=1, SHUT_WR=1, socket=MagicMock(return_value=socket)),
    )

    assert panel.project_overview() == {"ready": True}
    assert socket.sendall.call_args.args[0].endswith(b"\n")


def assert_world(data):
    """Open the received ZIP independently of the export implementation."""
    with ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        assert archive.read(WORLD_MEMBER) == WORLD_DATA


@pytest.mark.parametrize("server", SERVERS)
def test_export_rejects_archive_damage_at_unchanged_length(server, world_backup):
    config, archive = world_backup
    original = archive.read_bytes()
    assert original.count(WORLD_DATA) == 1
    damaged = original.replace(WORLD_DATA, b"!" * len(WORLD_DATA))
    assert len(damaged) == len(original)
    archive.write_bytes(damaged)

    with pytest.raises(ValueError), backup_file(config, server, str(archive)) as file:
        b"".join(file.chunks())


@pytest.mark.parametrize("server", SERVERS)
@pytest.mark.parametrize("checksum", [True, False], ids=["new-client", "old-client"])
def test_ssh_output_keeps_old_wire_and_verifies_new_wire(
    server, world_backup, backup_broker, checksum
):
    _, path = world_backup
    selection = base64.b64encode(json.dumps(["backup", server, str(path)]).encode())
    stream = io.BytesIO()
    download(backup_broker, selection, stream, checksum=checksum)
    header, body = stream.getvalue().split(b"\n", 1)
    parts = header.split()
    assert parts[0] == b"OMK-FILE"
    assert int(parts[2]) == len(body)
    assert parts[3:] == (
        [hashlib.sha256(body).hexdigest().encode()] if checksum else []
    )
    assert_world(body)
    path.write_bytes(body.replace(WORLD_DATA, b"!" * len(WORLD_DATA)))
    stream = io.BytesIO()
    with pytest.raises(BackupIntegrityError):
        download(backup_broker, selection, stream, checksum=checksum)
    assert stream.getvalue() == (b"OMK-ERROR backup_integrity\n" if checksum else b"")


@pytest.mark.parametrize("server", SERVERS)
def test_telegram_document_contains_verified_zip(
    server, world_backup, backup_broker, monkeypatch
):
    _, path = world_backup
    api = Telegram("123456789:" + "x" * 24)
    received = []

    class Connection:
        def request(self, method, url, fields, headers):
            body = b"".join(fields)
            assert len(body) == int(headers["Content-Length"])
            mime = f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode()
            parts = BytesParser(policy=policy.default).parsebytes(mime + body)
            received.append(
                next(
                    item.get_payload(decode=True)
                    for item in parts.iter_parts()
                    if item.get_filename()
                )
            )

        def getresponse(self):
            response = io.BytesIO(b'{"ok":true,"result":{}}')
            response.status = 200
            return response

        def close(self):
            pass

    monkeypatch.setattr(
        "omk.owner.telegram.transport.http.client.HTTPSConnection",
        lambda *_a, **_kw: Connection(),
    )
    with backup_broker.download("backup", server, str(path)) as opened:
        api.document_stream(22, opened)
    assert len(received) == 1
    assert_world(received[0])

    with backup_broker.download("backup", server, str(path)) as opened:
        damaged = ExportFile(
            opened.filename, opened.size, io.BytesIO(received[0][::-1]), opened.sha256
        )
        with pytest.raises(BackupIntegrityError):
            api.document_stream(22, damaged)
    assert len(received) == 1


@pytest.mark.parametrize("server", SERVERS)
def test_one_use_download_failure_then_retry(server, world_backup, backup_broker):
    _, path = world_backup
    original = path.read_bytes()
    downloads = Downloads(backup_broker, "https://owner.example.test")
    with Server(("127.0.0.1", 0), downloads) as listener:
        worker = Thread(target=listener.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        connection = HTTPConnection(*listener.server_address, timeout=5)

        def request(grant):
            connection.request("POST", grant.split(".test", 1)[1])
            with connection.getresponse() as response:
                return response.status, response.read()

        try:
            path.write_bytes(original[:-1])
            truncated = downloads.issue(server, str(path))
            assert request(truncated)[0] == 409
            assert request(truncated)[0] == 410
            path.write_bytes(original.replace(WORLD_DATA, b"!" * len(WORLD_DATA)))
            assert request(downloads.issue(server, str(path)))[0] == 409
            path.write_bytes(original)
            fresh = downloads.issue(server, str(path))
            status, received = request(fresh)
            assert status == 200
            assert_world(received)
            assert request(fresh)[0] == 410
        finally:
            connection.close()
            listener.shutdown()
            worker.join()


@pytest.mark.skipif(os.name == "nt", reason="POSIX rotation with a retained descriptor")
@pytest.mark.parametrize("server", SERVERS)
def test_export_pins_archive_when_rotation_replaces_path(server, world_backup):
    config, path = world_backup
    original = path.read_bytes()
    with backup_file(config, server, str(path)) as opened:
        path.unlink()
        path.write_bytes(original.replace(WORLD_DATA, b"!" * len(WORLD_DATA)))
        assert_world(b"".join(opened.chunks()))


@pytest.mark.parametrize("server", ["cte2"])
def test_native_attestation_is_persisted_without_hashing_the_inventory(world_backup):
    config, path = world_backup
    assert inventory(config, "cte2")[0].path == str(path)
    assert not list(config.private.glob("native-backup-*.json"))
    assert attest_native(config, "cte2") == 0
    assert len(list(config.private.glob("native-backup-*.json"))) == 1
    # A complete ZIP with valid internal CRCs is still a different archive.
    with ZipFile(path, "w") as archive:
        archive.writestr(WORLD_MEMBER, b"!" * len(WORLD_DATA))
    with pytest.raises(BackupIntegrityError), backup_file(config, "cte2", str(path)):
        pytest.fail("The archive must retain its originally verified digest")


def test_broker_without_checksum_keeps_reports_but_rejects_backups(monkeypatch):
    client = SocketPanel(None)
    monkeypatch.setattr(
        client,
        "_stream",
        lambda *_: nullcontext(io.BytesIO(b'{"file":"sample","size":1}\nx')),
    )
    with client.download("report", "sample") as opened:
        assert b"".join(opened.chunks()) == b"x"
    with (
        pytest.raises(BackupIntegrityError),
        client.download("backup", "cte2", "sample"),
    ):
        pytest.fail("A legacy broker cannot prove the identity of the archive")
