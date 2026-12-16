"""Test dependencies for launcher updates."""

import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from launcher.paths import bundle_entrypoint, runtime_directory
from launcher.updater import LauncherUpdater, acknowledge_health
from omk.distribution.updates import publish_update
from tests.fixtures.http import serve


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


@pytest.fixture
def portable_upgrade(updates, monkeypatch):
    """Start from an old portable executable with a health-accepted signed update."""
    temporary, repository, keys, archive, bootstrap = updates
    platform = "windows-x64" if sys.platform == "win32" else "linux-x64"
    monkeypatch.setattr("launcher.updater.current_platform", lambda: platform)
    monkeypatch.setattr("launcher.update.portable.current_platform", lambda: platform)
    root = temporary / "portable"
    entry = bundle_entrypoint(platform)
    runtime = runtime_directory("1.2")
    old = root / runtime_directory("1.1")
    cfg = "launcher/assets/deployment.json"
    files = {
        entry: b"old application",
        f"{old.name}/{cfg}": b"old settings",
        "release-info.json": json.dumps(
            {"version": "1.1", "platform": platform}
        ).encode(),
        "userdata/profile": b"private",
        "instances/cte2/options.txt": b"guiScale:4",
        "unrelated": b"user",
    }
    for name, value in files.items():
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(value)
    with zipfile.ZipFile(archive, "w") as bundle:
        program = zipfile.ZipInfo(entry)
        program.external_attr = 0o100755 << 16
        bundle.writestr(program, b"new application")
        bundle.writestr(f"{runtime}/{cfg}", b"new settings")
        bundle.writestr(
            "release-info.json", json.dumps({"version": "1.2", "platform": platform})
        )
    publish_update(repository, keys, archive, "1.2", entry, platform=platform)
    with serve(repository.parent) as (origin, _):
        prior = LauncherUpdater(root, origin, bootstrap, "1.1")
        current = prior.prepare(lambda _: None)
        accept_update(prior, current)
    child = LauncherUpdater(root, origin, bootstrap, "1.2")
    monkeypatch.setattr(sys, "executable", str(current.entrypoint))
    parent = Mock()
    monkeypatch.setattr(
        "launcher.update.portable.psutil.wait_procs", lambda procs, timeout: (procs, [])
    )
    return SimpleNamespace(
        root=root,
        old=old,
        new=root / runtime,
        executable=root / entry,
        child=child,
        update=current,
        parents=(parent,),
        files=files,
        zip=child.cache / "downloads" / f"{current.digest}.zip",
    )
