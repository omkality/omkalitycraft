"""Verify the real Windows pipe and file lifecycle using local child processes."""

import hashlib
import os
import subprocess
from zipfile import ZipFile

import pytest

from tests.fixtures.unit.owner.backup_download import (  # noqa: F401
    WORLD_DATA,
    WORLD_MEMBER,
    world_backup_fixture,
)
from tests.fixtures.unit.owner.windows_download import windows_download_check

__all__ = ["windows_download_check"]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Native Windows pipe")


@pytest.mark.parametrize("server", ["dj2", "cte2"])
@pytest.mark.parametrize(
    ("mode", "change", "expected"),
    [
        ("after", "none", "TimeoutException"),
        ("header", "none", "TimeoutException"),
        ("idle", "none", "TimeoutException"),
        ("cancel", "none", "OperationCanceledException"),
        ("slow", "none", "saved"),
        ("plain", "corrupt", "ArchiveIntegrityException"),
        ("plain", "truncate", "EndOfStreamException"),
        ("plain", "old-broker", "ArchiveIntegrityException"),
    ],
)
def test_native_download_bounds_and_retry(
    windows_download_check, world_backup, tmp_path, mode, change, expected
):
    _, archive = world_backup
    payload = archive.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    header = f"OMK-FILE backup.zip {len(payload)}"
    target = tmp_path / "saved"
    target.mkdir()
    wire = tmp_path / "stream"

    def run(script):
        result = subprocess.run(
            [str(windows_download_check), script, str(target), str(wire)],
            capture_output=True,
            check=True,
            text=True,
            timeout=8,
        )
        return result.stdout.strip()

    data = {
        "none": payload,
        "old-broker": payload,
        "corrupt": payload.replace(WORLD_DATA, b"!" * len(WORLD_DATA)),
        "truncate": payload[:-1],
    }[change]
    suffix = f" {digest}" if change != "old-broker" else ""
    # The old implementation must see a valid header when reproducing its
    # unbounded wait, so the baseline harness exercises its original protocol.
    if os.environ.get("OMK_TEST_OWNER_WRAPPER"):
        suffix = ""
    wire.write_bytes(f"{header}{suffix}\n".encode() + data)
    assert run(mode) == expected

    if expected != "saved":
        assert not list(target.iterdir())
        wire.write_bytes(f"{header} {digest}\n".encode() + payload)
        assert run("plain") == "saved"
    assert [file.name for file in target.iterdir()] == ["backup.zip"]
    with ZipFile(target / "backup.zip") as received:
        assert received.testzip() is None
        assert received.read(WORLD_MEMBER) == WORLD_DATA
