"""Exercise the owner's Mac SSH companion using only disposable local processes."""

import asyncio
import base64
import hashlib
import io
import os
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from omk.owner.export_files import ExportFile
from omk.owner.telegram.__main__ import download
from scripts import macos_owner_tui as mac
from tests.fixtures.unit.owner.backup_download import world_backup_fixture  # noqa: F401

TICKET = b"f" * 32
CHOICE = base64.b64encode(b'["backup","dj2","/tmp/world.zip"]')


def test_invitation_path_and_download_messages():
    for kind, value in [(b"CLIP", b"Ab3-_"), (b"CLIP_PATH", b"/worlds/hello.zip")]:
        assert mac.clipboard(kind + b" " + base64.b64encode(value)) == value
    assert mac.request(b"DOWNLOAD " + TICKET + b" " + CHOICE) == (
        TICKET.decode(),
        CHOICE.decode(),
        True,
    )
    payload = base64.b64encode(b'["report","abc"]')
    assert not mac.request(b"DOWNLOAD " + TICKET + b" " + payload)[-1]


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        (b"CLIP", b"not an invite"),
        (b"CLIP", b"x" * 129),
        (b"CLIP_PATH", b"/worlds/../x.zip"),
        (b"CLIP_PATH", b"/a/b.zip\n"),
        (b"CLIP_PATH", b"rel/a.zip"),
        (b"DOWNLOAD " + TICKET, b'["backup","dj2"]'),
        (b"DOWNLOAD " + TICKET, b'["unknown","id"]'),
        (b"DOWNLOAD invalid", b'["report","id"]'),
    ],
)
def test_bad_event_never_reaches_a_subprocess(kind, payload):
    handler = mac.request if kind.startswith(b"DOWNLOAD") else mac.clipboard
    with pytest.raises(ValueError):
        handler(kind + b" " + base64.b64encode(payload))


def transfer(folder, data, backup=True, exit_code=0):
    async def run():
        events = []
        async with mac.child(
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); sys.exit(int(sys.argv[1]))",
            str(exit_code),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        ) as proc:
            proc.stdin.write(data)
            proc.stdin.close()
            path = await mac.receive(
                proc, folder, backup, events.append, start=6, idle=3
            )
            assert events[-1] == f"copying {path.stat().st_size} {path.stat().st_size}"
            return path

    return asyncio.run(run())


@pytest.mark.parametrize("server", ["cte2", "dj2"])
def test_real_broker_wire_and_no_overwrite(server, world_backup, tmp_path):
    _, archive = world_backup
    payload = archive.read_bytes()

    @contextmanager
    def opened(kind, selected, path):
        assert (kind, selected, path) == ("backup", "dj2", "/tmp/world.zip")
        yield ExportFile(
            "backup.zip",
            len(payload),
            io.BytesIO(payload),
            hashlib.sha256(payload).hexdigest(),
        )

    wire = io.BytesIO()
    download(SimpleNamespace(download=opened), CHOICE.decode(), wire, checksum=True)
    folder = tmp_path / "Новая папка"
    folder.mkdir()
    original = folder / "backup.zip"
    original.write_bytes(b"keep")
    result = transfer(folder, wire.getvalue())
    assert result != original and result.read_bytes() == payload
    assert original.read_bytes() == b"keep"
    assert not list(folder.glob("*.part"))


def test_report_download_validates_json(tmp_path):
    assert transfer(tmp_path, b"OMK-FILE a.json 2\n{}", False).read_bytes() == b"{}"
    with pytest.raises(ValueError):
        transfer(tmp_path, b"OMK-FILE b.json 2\n[]", False)
    assert [p.name for p in tmp_path.iterdir()] == ["a.json"]


@pytest.mark.parametrize(
    ("header", "body", "exit_code", "reason"),
    [
        (b"OMK-FILE backup.zip 2", b"aa", 0, mac.Corrupt),
        (b"OMK-ERROR backup_integrity", b"", 1, mac.Corrupt),
        (b"OMK-FILE ../backup.zip 2", b"aa", 0, ValueError),
        (b"OMK-FILE other.command 2", b"aa", 0, ValueError),
        (b"OMK-FILE backup.zip 2 " + b"0" * 64, b"aa", 0, mac.Corrupt),
        (b"OMK-FILE backup.zip 2 " + b"0" * 64, b"a", 0, EOFError),
        (b"OMK-FILE backup.zip 2 " + b"0" * 64, b"aaa", 0, OSError),
        (b"OMK-FILE backup.zip 2 " + b"0" * 64, b"aa", 1, OSError),
    ],
)
def test_rejected_transfers_leave_no_files(tmp_path, header, body, exit_code, reason):
    with pytest.raises(reason):
        transfer(tmp_path, header + b"\n" + body, exit_code=exit_code)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "prefix", [b"", b"OMK-FILE a.json 2\n{", b"OMK-FILE a.json 2\n{}"]
)
def test_deadline_kills_stalled_transfer(tmp_path, prefix):
    async def run():
        async with mac.child(
            sys.executable,
            "-c",
            "import sys,time; sys.stdout.buffer.write(bytes.fromhex(sys.argv[1])); sys.stdout.flush(); time.sleep(20)",
            prefix.hex(),
            stdout=asyncio.subprocess.PIPE,
        ) as proc:
            with pytest.raises(TimeoutError):
                await mac.receive(
                    proc,
                    tmp_path,
                    False,
                    lambda _: None,
                    start=4 if prefix else 0.1,
                    idle=0.1,
                )
        assert proc.returncode is not None

    asyncio.run(run())
    assert not list(tmp_path.iterdir())


def test_folder_cancel_returns_receipt(monkeypatch):
    monkeypatch.setattr(mac, "choose", AsyncMock(return_value=None))
    status = []
    asyncio.run(mac.download(CHOICE.decode(), True, status.append))
    assert status == ["choosing", "cancelled"]


@pytest.mark.skipif(os.name == "nt", reason="Unix owner directories")
def test_owner_events_stay_private(tmp_path):
    home = mac.private(tmp_path / "owner")
    mac.report(home, b"CRASH " + TICKET + b" " + base64.b64encode(b'{"tested":true}'))
    saved = home / "CrashReports" / ("client-crash-" + TICKET.decode() + ".json")
    assert saved.read_bytes() == b'{"tested":true}'
    assert not saved.stat().st_mode & 0o077
    for attempt in (b"first", b"second"):
        mac.report(home, base64.b64encode(b"OmkalityCraft | World reset | " + attempt))
    assert (home / "OmkalityCraft-Wipe.log").read_bytes().endswith(b"second")
    link = tmp_path / "redirect"
    link.symlink_to(home)
    with pytest.raises(PermissionError):
        mac.private(link)


def test_stream_sends_selection_and_returns_ticketed_progress(monkeypatch, tmp_path):
    payload = b"stand-in"
    wire = (
        b"OMK-FILE backup.zip 8 "
        + hashlib.sha256(payload).hexdigest().encode()
        + b"\n"
        + payload
    )
    program = (
        "import sys; assert sys.argv[1:]=="
        + repr([CHOICE.decode(), "--checksum"])
        + "; sys.stdout.buffer.write("
        + repr(wire)
        + ")"
    )
    monkeypatch.setattr(mac, "CHANNEL", (sys.executable, "-c", program))
    monkeypatch.setattr(mac, "choose", AsyncMock(return_value=tmp_path))

    async def consume():
        agent = mac.Companion(tmp_path)
        reader = asyncio.StreamReader()
        sink = bytearray()
        pipe = SimpleNamespace(
            stdout=reader, stdin=SimpleNamespace(write=sink.extend, drain=AsyncMock())
        )
        reader.feed_data(b"DOWNLOAD " + TICKET + b" " + CHOICE + b"\n")
        loop = asyncio.create_task(agent.listen(pipe))
        async with asyncio.timeout(8):
            while agent.job is None:
                await asyncio.sleep(0.01)
            await agent.job
            reader.feed_data(b"\n")
            reader.feed_eof()
            await loop
        assert bytes(sink) == TICKET + b" 1 done\n"

    asyncio.run(consume())
    assert (tmp_path / "backup.zip").read_bytes() == payload
