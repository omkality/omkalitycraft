"""Verify download selection, transport bounds and one-use redemption."""

import hashlib
import io
import json
from contextlib import nullcontext
from http.client import HTTPConnection
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from omk.owner import hourly_backups
from omk.owner.backup_integrity import BackupIntegrityError
from omk.owner.export_files import CHUNK, ExportFile, backup_file
from omk.owner.telegram.downloads import Downloads, Server
from omk.owner.telegram.socket_panel import serve_request
from omk.owner.telegram.transport import MAX_DOCUMENT_BYTES, Telegram
from tests.fixtures.unit.owner.telegram import (  # noqa: F401
    OUTSIDER,
    OWNER,
    chat_fixture,
)


def test_only_listed_backup_can_be_exported(tmp_path):
    root = tmp_path.resolve()
    folder = root / "simplebackups"
    folder.mkdir()
    path = folder / "world_test.zip"
    payload = b"synthetic world"
    with ZipFile(path, "w") as archive:
        archive.writestr("world/level.dat", payload)
    private = root / ".omk-admin"
    private.mkdir(mode=0o700)
    config = SimpleNamespace(
        private=private, servers={"cte2": root}, game_consoles={"cte2": True}
    )
    with backup_file(config, "cte2", str(path)) as opened:
        assert opened.filename == "cte2-world_test.zip"
        assert b"".join(opened.chunks()) == path.read_bytes()
    with pytest.raises(ValueError), backup_file(config, "dj2", str(path)):
        pytest.fail("A selection from another server should not be opened")
    outside = root / "outside.zip"
    outside.write_bytes(path.read_bytes())
    with pytest.raises(ValueError), backup_file(config, "cte2", str(outside)):
        pytest.fail("An archive outside the inventory should not be opened")


@pytest.mark.parametrize(
    ("server", "adapter"), [("cte2", "forge-120"), ("pumpkin", "pumpkin-msmp-v1")]
)
def test_configured_game_server_exports_cold_archive_using_its_recorded_digest(
    tmp_path, monkeypatch, server, adapter
):
    root = tmp_path.resolve()
    private = root / ".omk-admin"
    private.mkdir(mode=0o700)
    config = SimpleNamespace(
        private=private,
        servers={server: root},
        game_consoles={server: SimpleNamespace(adapter=adapter)},
    )
    snapshot = "snapshot-" + "0" * 32
    path = hourly_backups._path(config, server) / "store" / snapshot / "archive.zip"
    path.parent.mkdir(parents=True)
    data = b"managed archive from a protected snapshot"
    path.write_bytes(data)
    monkeypatch.setattr(
        hourly_backups,
        "_exports",
        lambda _: [
            {
                "time": "2026-12-08T14:00:00+00:00",
                "bytes": len(data),
                "snapshot": snapshot,
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        ],
    )

    with backup_file(config, server, str(path)) as opened:
        assert b"".join(opened.chunks()) == data
    path.write_bytes(data.replace(b"protected", b"untrusted"))
    with pytest.raises(BackupIntegrityError), backup_file(config, server, str(path)):
        pytest.fail("A changed managed archive should be rejected")


def test_broker_copies_bytes_without_adding_a_json_error_after_truncation():
    payload = b"x" * (CHUNK + 512)
    backend = Mock()
    backend.download.return_value = nullcontext(
        ExportFile("example.zip", len(payload) + 1, io.BytesIO(payload))
    )
    source = io.BytesIO(
        b'{"operation":"download","args":["backup","cte2","selection"],"kwargs":{}}\n'
    )
    sink = io.BytesIO()
    serve_request(backend, source, sink)
    header, data = sink.getvalue().split(b"\n", 1)
    assert json.loads(header) == {"file": "example.zip", "size": len(payload) + 1}
    assert data == payload
    backend.download.assert_called_once_with("backup", "cte2", "selection")


def test_telegram_stream_respects_hosted_upload_limit(monkeypatch):
    api = Telegram("123456789:" + "x" * 24)
    calls = []

    def upload(method, body, content_type, *, length, timeout):
        data = b"".join(body)
        assert method == "sendDocument"
        assert content_type.startswith("multipart/form-data; boundary=")
        assert length == len(data)
        assert timeout > 15
        calls.append(data)

    monkeypatch.setattr(api, "_call", upload)
    with io.BytesIO(b"archive-data") as stream:
        api.document_stream(OWNER, ExportFile("world.zip", 12, stream))
    assert len(calls) == 1
    assert b'filename="world.zip"' in calls[0]
    assert b"\r\n\r\narchive-data\r\n" in calls[0]
    with io.BytesIO() as stream, pytest.raises(ValueError, match="upload limit"):
        api.document_stream(
            OWNER, ExportFile("world.zip", MAX_DOCUMENT_BYTES + 1, stream)
        )
    assert len(calls) == 1


def test_large_backup_link_is_offered_only_to_bound_owner(chat):
    path = "/backup/world_1.zip"
    chat.bot.downloads = Downloads(chat.backend, "https://owner.example.test")
    row = {"path": path, "bytes": MAX_DOCUMENT_BYTES + 1, "time": 0}
    chat.bot.backup_details("cte2", row)
    chat.bot.handle(chat.callback("Скачать ZIP", sender=OUTSIDER, chat=OUTSIDER))
    assert "Открыть скачивание" not in chat.buttons
    chat.tap("Скачать ZIP")
    assert chat.buttons["Открыть скачивание"]["url"].startswith(
        "https://owner.example.test/owner-download/"
    )
    assert path not in chat.text
    chat.backend.download.assert_not_called()
    chat.api.document_stream.assert_not_called()
    chat.api.send.assert_called_once()


def test_preview_does_not_consume_link_and_archive_is_sent_once():
    payload = b"zip" * (CHUNK // 2)
    backend = Mock()
    backend.download.return_value = nullcontext(
        ExportFile("cte2.zip", len(payload), io.BytesIO(payload))
    )
    downloads = Downloads(backend, "https://owner.example.test")
    path = downloads.issue("cte2", "/backup/world.zip").split(".test", 1)[1]
    with Server(("127.0.0.1", 0), downloads) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        connection = HTTPConnection(*server.server_address, timeout=5)
        try:
            connection.request("GET", path)
            with connection.getresponse() as preview:
                assert preview.status == 200
                assert preview.getheader("Cache-Control") == "private, no-store"
                assert b"<form" in preview.read()
            backend.download.assert_not_called()

            connection.request("POST", path)
            with connection.getresponse() as response:
                assert response.status == 200
                assert (
                    response.getheader("Content-Disposition")
                    == 'attachment; filename="cte2.zip"'
                )
                assert response.read() == payload

            connection.request("POST", path)
            with connection.getresponse() as repeated:
                assert repeated.status == 410
                assert repeated.read() == b""
        finally:
            connection.close()
            server.shutdown()
            worker.join()
    backend.download.assert_called_once_with("backup", "cte2", "/backup/world.zip")
