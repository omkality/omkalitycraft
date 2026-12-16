"""Isolated build and smoke operations for the macOS verification command."""

import hashlib
from unittest.mock import Mock

import pytest

from scripts.release import check_macos as mac


@pytest.fixture(name="mac_build")
def mac_build_fixture(tmp_path, monkeypatch):
    """Keep the orchestrator real while replacing native tools with recorded calls."""
    archive = tmp_path / "test.zip"
    archive.write_bytes(b"checked launcher")
    ops = Mock()
    ops.build.return_value = archive
    ops.verify_materials.return_value = {"sha256": mac.sha256_file(archive)}
    ops._revision.return_value = ("b" * 40, False)
    ops.current_platform.return_value = "macos-arm64"
    for name in (
        "current_platform",
        "build",
        "verify_materials",
        "_revision",
        "_native_tests",
        "prepare",
        "smoke_archive",
        "smoke_upgrade",
        "smoke_finder",
    ):
        monkeypatch.setattr(mac, name, getattr(ops, name))
    return ops


@pytest.fixture(name="mac_candidate")
def mac_candidate_fixture(monkeypatch):
    """Supply the public TUF root locally with no network or private signing keys."""
    root = b"trusted public root"
    client = Mock(base_url="https://example.test", timeout=30)
    opener = client._opener.open.return_value
    opener.__enter__ = Mock(return_value=opener)
    opener.__exit__ = Mock(return_value=False)
    opener.read.return_value = root
    monkeypatch.setattr(mac, "DraslClient", Mock(return_value=client))
    return {
        "version": "0.3.23.dev1",
        "origin": client.base_url,
        "tuf_root_sha256": hashlib.sha256(root).hexdigest(),
        "minimum_pack_generations": {"pumpkin": 1},
        "download_mirrors": ["https://mirror.example.test"],
    }
