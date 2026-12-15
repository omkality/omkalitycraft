"""Exercise TUF generations with independent publishers and real clients."""

import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from tuf.ngclient import Updater

from launcher.updater import LauncherUpdater
from omk.distribution.updates import _signer, publish_update
from tests.fixtures.http import serve
from tests.fixtures.unit.launcher.launcher_updates import updates

__all__ = ["updates"]


def test_staggered_release_preserves_the_previous_mac_target(updates, monkeypatch):
    directory, repository, keys, archive, root = updates
    mac = "macos-arm64"
    monkeypatch.setattr("launcher.updater.current_platform", lambda: mac)

    def publish(platform, version):
        publish_update(
            repository, keys, archive, version, "OmkalityCraft", platform=platform
        )

    publish(mac, "1.1.0")
    publish("windows-x64", "1.2.0")
    publish("linux-x64", "1.2.0")
    with serve(directory / "cdn") as (url, requests):
        current = LauncherUpdater(directory / "current", url, root, "1.1.0")
        assert current.prepare(lambda _: None) is None
        assert not any("/targets/" in path for path, _ in requests)

        older = LauncherUpdater(directory / "older", url, root, "1.0.0")
        update = older.prepare(lambda _: None)
        assert update is not None and update.version == "1.1.0"
        assert any("/targets/macos-arm64/" in path for path, _ in requests)

        publish(mac, "1.2.0")
        update = current.prepare(lambda _: None)
        assert update is not None and update.version == "1.2.0"
        assert not any(
            "/targets/" in path and "/targets/macos-arm64/" not in path
            for path, _ in requests
        )


def _process(directory, platform, mode):
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "tests.fixtures.unit.launcher.publish_worker",
            mode,
            str(directory),
            platform,
        ],
    )


def _wait_for(path, *, timeout=4):
    deadline = time.monotonic() + timeout
    while not path.exists():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def _confirmed(directory, root, platforms, step):
    client_dir = directory / step
    client_dir.mkdir()
    with serve(directory / "cdn") as (url, _):
        client = Updater(str(client_dir), url + "/updates/metadata/", bootstrap=root)
        client.refresh()
        for platform in ("windows-x64", "linux-x64", "macos-arm64"):
            target = client.get_targetinfo(platform + "/launcher.zip")
            if platform in platforms:
                assert target is not None, platform
                received = client.download_target(
                    target,
                    str(client_dir / f"{platform}.zip"),
                    target_base_url=url + "/updates/targets/",
                )
                assert (
                    Path(received).read_bytes()
                    == (directory / "bundle.zip").read_bytes()
                )
            else:
                assert target is None, platform


@pytest.mark.parametrize("seeded", [True, False])
def test_independent_publishers_preserve_each_others_platform(updates, seeded):
    from launcher.install import current_platform  # noqa: PLC0415

    directory, repository, _, _, root = updates
    initial = {current_platform()} if seeded else set()
    if not seeded:
        repository.rename(directory / "saved-fixture")
    first_platform, second_platform = sorted(
        {"windows-x64", "linux-x64", "macos-arm64"} - initial
    )[:2]
    first = _process(directory, first_platform, "concurrent")
    second = None
    try:
        assert _wait_for(directory / f"{first_platform}.entered")
        second = _process(directory, second_platform, "concurrent")
        assert _wait_for(directory / f"{second_platform}.started")
        # A concurrent reader of the previous generation reaches this hook.
        # A serialized publisher waits until the first has committed.
        _wait_for(directory / f"{second_platform}.entered", timeout=0.6)
        (directory / "continue").touch()
        assert first.wait(timeout=12) == second.wait(timeout=12) == 0
    finally:
        for process in (first, second):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    _confirmed(
        directory,
        (repository / "metadata/1.root.json").read_bytes() if not seeded else root,
        initial | {first_platform, second_platform},
        "combined",
    )


def test_interrupted_publication_cannot_enter_next_generation(updates):
    from launcher.install import current_platform  # noqa: PLC0415

    directory, repository, _, _, root = updates
    current = current_platform()
    interrupted, other = sorted({"windows-x64", "linux-x64", "macos-arm64"} - {current})
    timestamp = repository / "metadata/timestamp.json"
    initial = timestamp.read_bytes()
    with _process(directory, interrupted, "interrupt") as process:
        assert process.wait(timeout=10) == 47
    assert timestamp.read_bytes() == initial
    _confirmed(directory, root, {current}, "before-retry")
    with _process(directory, other, "plain") as process:
        assert process.wait(timeout=10) == 0
    _confirmed(directory, root, {current, other}, "after-other-publisher")
    with _process(directory, interrupted, "plain") as process:
        assert process.wait(timeout=10) == 0
    _confirmed(directory, root, {current, other, interrupted}, "after-retry")


@pytest.mark.skipif(os.name == "nt", reason="POSIX key creation modes")
def test_private_key_is_never_created_with_public_permissions(tmp_path, monkeypatch):
    folder = tmp_path / "keys"
    modes = []
    open_file = os.open
    original_path_open = Path.open

    def observe(path, flags, mode=0o777, **kwargs):
        descriptor = open_file(path, flags, mode, **kwargs)
        if Path(path).parent == folder and flags & os.O_CREAT:
            modes.append(stat.S_IMODE(os.fstat(descriptor).st_mode))
        return descriptor

    original_umask = os.umask(0o022)
    try:

        def observe_path_open(path, mode="r", *args, **kwargs):
            output = original_path_open(path, mode, *args, **kwargs)
            if path.parent == folder and mode == "xb":
                modes.append(stat.S_IMODE(os.fstat(output.fileno()).st_mode))
            return output

        monkeypatch.setattr(Path, "open", observe_path_open)
        monkeypatch.setattr(os, "open", observe)
        first = _signer(folder, "targets").public_key
        existing = (folder / "targets.pem").read_bytes()
        assert _signer(folder, "targets").public_key == first
        assert (folder / "targets.pem").read_bytes() == existing
        assert modes == [0o600]
    finally:
        os.umask(original_umask)
