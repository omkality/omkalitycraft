"""Synthetic archives bound to an ephemeral TUF channel and a fake GitHub."""

import json
from importlib.metadata import version
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PyInstaller.archive.writers import CArchiveWriter

from launcher.paths import MACOS_RUNTIME, bundle_entrypoint, runtime_directory
from launcher.releases import sha256_file
from launcher.version import VERSION
from scripts.release import launcher_github as gh
from scripts.release.candidate import MAC, TRUST, Candidate, Policy
from scripts.release.launcher_native import acceptance
from scripts.release.record_deployment import PLATFORMS
from scripts.release.release_materials import write_materials


def make_archive(item, platform, files, root, work, *, identity=True, deployment=None):
    """Use a real PyInstaller data table for the one-file archive."""
    filename = files / item.filename(platform)
    info = {
        "schema": 1,
        "version": item.version,
        "platform": platform,
        "python": "3.14.2",
        "pyinstaller": version("pyinstaller"),
    }
    if identity:
        info["candidate"] = item.identity
    with ZipFile(filename, "w") as archive:
        archive.writestr(bundle_entrypoint(platform), b"test")
        archive.writestr("components.json", b'{"components":[]}')
        archive.writestr("THIRD_PARTY_NOTICES.txt", b"fixture")
        archive.writestr("release-info.json", json.dumps(info))
        settings = work / "deployment.json"
        settings.write_text(json.dumps(deployment or item.policy.deployment(platform)))
        assets = [
            ("launcher/assets/" + name, path)
            for name, path in (
                ("deployment.json", settings),
                ("release-keys.json", TRUST),
                ("tuf-root.json", root),
            )
        ]
        if platform == MAC:
            runtime = work / "test-runtime"
            CArchiveWriter(runtime, [(n, str(p), True, "x") for n, p in assets], "test")
            # The simulator can run on Windows. The embedded Mac paths are POSIX.
            archive.writestr(
                "OmkalityCraft.app/Contents/MacOS/" + MACOS_RUNTIME,
                runtime.read_bytes().replace(
                    b"launcher\\assets\\", b"launcher/assets/"
                ),
            )
        else:
            for name, path in assets:
                archive.write(path, runtime_directory(item.version) + "/" + name)
    write_materials(filename, item.version, platform)


@pytest.fixture(name="release_set")
def release_set_fixture(mac_channel, tmp_path):
    """Three unique candidate archives and manual acceptance receipts."""
    files = tmp_path / "assets"
    files.mkdir()
    root = mac_channel.public / "root.json"
    policy = Policy(
        "https://cdn.example.org",
        sha256_file(root),
        dict.fromkeys(["dj2", "cte2", "horizon", "pumpkin"], 1),
        [],
        False,
        "unsigned",
    )
    item = Candidate(VERSION, "a" * 40, policy)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    for platform in PLATFORMS:
        make_archive(item, platform, files, root, tmp_path)
        data = acceptance(item, platform, sha256_file(files / item.filename(platform)))
        (receipts / f"{platform}.json").write_text(json.dumps(data))
    gh.assemble(item, files)
    return SimpleNamespace(
        item=item,
        files=files,
        receipts=receipts,
        root=root,
        work=tmp_path,
        channel=mac_channel,
    )


class FakeGitHub:
    """Store draft changes in memory without credentials or network access."""

    def __init__(self, item):
        self.item = item
        self.branch = item.commit
        self.release = None
        self.writes = []
        self.latest = None

    def request(self, method, path, body=None):
        """Imitate the subset of tag and draft API operations under test."""
        if method != "GET":
            self.writes.append((method, path, body))
        if path.startswith("git/ref/tags/"):
            return {"object": {"type": "tag", "sha": "b" * 40}}
        if path.startswith("git/tags/"):
            return {
                "tag": self.item.tag,
                "object": {"type": "commit", "sha": self.item.commit},
            }
        if path.startswith("git/ref/heads/"):
            assert path.endswith("dev" if self.item.preview else "master")
            return {"object": {"sha": self.branch}}
        if path.startswith("releases?"):
            return [self.release] if self.release else []
        if path == "releases" and method == "POST":
            self.release = {**body, "id": 1, "assets": []}
            return self.release
        if path == "releases/1":
            if method == "PATCH":
                self.release.update(body)
                if body.get("make_latest") == "true":
                    self.latest = self.release
            return self.release
        if path == "releases/latest":
            return self.latest
        raise AssertionError(path)

    def upload(self, release_id, path):
        """Model GitHub-provided SHA-256 values."""
        assert release_id == 1
        self.release["assets"].append(
            {
                "name": path.name,
                "size": path.stat().st_size,
                "state": "uploaded",
                "digest": "sha256:" + sha256_file(path),
            }
        )
