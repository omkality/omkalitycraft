"""Disposable signed manifests, portable launcher and channel for Mac release tests."""

import json
import shutil
import zipfile
from importlib import metadata
from types import SimpleNamespace

import pytest

from launcher.horizon_profile import HORIZON_MACOS_MINIMUM, horizon_programs
from launcher.paths import bundle_entrypoint
from launcher.releases import sha256_file
from omk.distribution.publish import build_release, signing_key
from omk.distribution.updates import publish_update
from scripts.release import stage_macos as mac
from scripts.release.release_materials import write_materials


@pytest.fixture(name="mac_channel")
def mac_channel_fixture(tmp_path):
    """Provide the original single-platform signing test channel."""
    return temporary_channel(tmp_path, "1.0.0")


def temporary_channel(tmp_path, previous_version: str):
    """Use a real portable ZIP and strip the root key before routine signing."""
    version = "1.1.0"
    archive = tmp_path / "bundle" / f"OmkalityCraft-{version}-{mac.MAC}.zip"
    archive.parent.mkdir()
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(bundle_entrypoint(mac.MAC), b"mac test")
        bundle.writestr("components.json", b'{"components":[]}')
        bundle.writestr("THIRD_PARTY_NOTICES.txt", b"fixture")
        bundle.writestr(
            "release-info.json",
            json.dumps(
                {
                    "schema": 1,
                    "version": version,
                    "platform": mac.MAC,
                    "python": "3.14.2",
                    "pyinstaller": metadata.version("pyinstaller"),
                }
            ),
        )
    write_materials(archive, version, mac.MAC)
    digest = sha256_file(archive)
    keys = tmp_path / "keys"
    repository = tmp_path / "previous"
    for platform in ("windows-x64", "linux-x64", mac.MAC):
        root = publish_update(
            repository,
            keys,
            archive,
            previous_version,
            bundle_entrypoint(mac.MAC),
            platform=platform,
        )
    (keys / "root.pem").unlink()
    public = tmp_path / "public"
    public.mkdir()
    shutil.copyfile(root, public / "root.json")
    for role in ("targets", "snapshot", "timestamp"):
        shutil.copyfile(root.parent / f"{role}.json", public / f"{role}.json")
    report = tmp_path / "verification.json"
    values = {
        "kind": "candidate",
        "dirty": False,
        "commit": "c" * 40,
        "archive": archive.name,
        "version": version,
        "platform": mac.MAC,
        "checks": list(mac.CHECKS),
        "sha256": digest,
        "tuf_root_sha256": sha256_file(root),
        "minimum_pack_generations": {"pumpkin": 1},
        "manual_game_checks": "pending",
    }
    report.write_text(json.dumps(values))
    return SimpleNamespace(
        public=public,
        keys=keys,
        archive=archive,
        digest=digest,
        report=report,
        values=values,
        out=tmp_path / "new",
        repository=repository,
    )


@pytest.fixture(name="mac_horizon")
def mac_horizon_fixture(tmp_path, monkeypatch):
    """Use temporary, independently verified keys for all three game profiles."""
    public = tmp_path / "public-game"
    public.mkdir()
    (public / "first-mac-pack").touch()
    source = tmp_path / "pack"
    key_file = tmp_path / "pack.pem"
    trust = tmp_path / "trusted.json"
    key = signing_key(key_file, trust)
    monkeypatch.setattr(mac, "TRUST", trust)

    def create(platform, destination):
        for name in (
            *horizon_programs(platform),
            "horizon/version.json",
            "horizon/research-lock.json",
        ):
            file = destination / "files" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(name.encode())
        launch = {"server": "play.example.test:25565"}
        (destination / "launch.json").write_text(json.dumps(launch))
        envelope = build_release(
            destination / "files",
            pack_id="horizon",
            loader="horizon",
            platform=platform,
            version="test.1",
            minecraft="26.3",
            key=key,
            minimum_launcher_version=HORIZON_MACOS_MINIMUM,
            generation=1,
            launch=launch,
        )
        return json.dumps(envelope).encode()

    for platform in ("linux-x64", "windows-x64"):
        (public / f"{platform}.json").write_bytes(create(platform, tmp_path / platform))
    create(mac.MAC, source)
    return SimpleNamespace(
        public=public,
        source=source,
        key_file=key_file,
        trust=trust,
        out=tmp_path / "signed",
    )
