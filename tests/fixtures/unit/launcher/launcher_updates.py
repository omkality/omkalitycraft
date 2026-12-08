"""Test dependencies for launcher updates."""

import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from launcher.updater import acknowledge_health
from omk.distribution.updates import publish_update


@pytest.fixture
def updates(tmp_path: Path):
    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("OmkalityCraft", b"test executable payload")
        bundle.writestr("_internal/config.json", b"{}")
    repository = tmp_path / "cdn/updates"
    keys = tmp_path / "keys"
    root = publish_update(repository, keys, archive, "1.1.0", "OmkalityCraft")
    return tmp_path, repository, keys, archive, root.read_bytes()


def accept_update(updater, prepared):
    """Run the real handoff and simulate the child acknowledging startup."""

    def start(command, **_):
        acknowledge_health(updater.root, Path(command[4]), command[6])
        process = Mock()
        process.poll.return_value = None
        return process

    with patch("launcher.updater.subprocess.Popen", side_effect=start):
        assert updater.handoff(prepared)
