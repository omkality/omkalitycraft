"""Acceptance checks for online public inputs and separate offline Mac releases."""

import io
import json
import shutil
import zipfile
from urllib.error import HTTPError

import pytest
from tuf.api import exceptions as tuf_errors
from tuf.ngclient import Updater

from launcher.paths import bundle_entrypoint
from launcher.releases import ReleaseError, read_release, sha256_file
from omk.distribution.publish import signing_key
from omk.distribution.updates import publish_update
from scripts.release import stage_macos as mac
from tests.fixtures.http import serve
from tests.fixtures.unit.release.macos_stage import (
    mac_channel_fixture,  # noqa: F401
    mac_horizon_fixture,  # noqa: F401
)


def _launcher(c):
    mac.stage_launcher(c.public, c.report, c.keys, c.digest, c.out)


def _game(c):
    mac.stage_horizon(c.public, c.source, c.key_file, "test.1", 1, c.out)


def test_online_snapshot_only_downloads_public_inputs(
    tmp_path, mac_channel, mac_horizon, monkeypatch
):
    c = mac_channel
    out = tmp_path / "fetched"
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "origin": "https://example.test",
                "tuf_root_sha256": c.values["tuf_root_sha256"],
            }
        )
    )

    def fetch(client, path):
        if path.endswith("root.json"):
            return (c.public / "root.json").read_bytes()
        platform = path.split("/")[-2]
        if platform == mac.MAC:
            raise HTTPError(path, 404, "absent", {}, io.BytesIO())
        return (mac_horizon.public / f"{platform}.json").read_bytes()

    monkeypatch.setattr(mac, "_fetch", fetch)
    with serve(c.repository) as (origin, _):
        monkeypatch.setattr(
            mac,
            "Updater",
            lambda folder, _, **kw: Updater(folder, origin + "/metadata/", **kw),
        )
        mac.fetch_public(settings, out)
        mac.verify_current(settings, out)
        stale = tmp_path / "stale"
        shutil.copytree(out, stale)
        (stale / "timestamp.json").write_bytes(b"old")
        with pytest.raises(ValueError, match="live channel changed"):
            mac.verify_current(settings, stale)
    assert sorted(p.name for p in out.iterdir()) == [
        "first-mac-pack",
        "linux-x64.json",
        "root.json",
        "snapshot.json",
        "targets.json",
        "timestamp.json",
        "windows-x64.json",
    ]
    assert mac._generation(out) == 0


def test_mac_delta_works_for_real_tuf_clients_without_private_root(
    tmp_path, mac_channel
):
    c = mac_channel
    previous = (c.public / "timestamp.json").read_bytes()
    _launcher(c)
    assert (c.public / "timestamp.json").read_bytes() == previous
    assert not (c.keys / "root.pem").exists()
    assert len(list((c.out / "github").iterdir())) == 4
    assert sha256_file(c.out / "github" / "OmkalityCraft-macos-arm64.zip") == c.digest
    assert (
        json.loads((c.out / "acceptance.json").read_bytes())["accepted_sha256"]
        == c.digest
    )
    delta = c.out / "cdn/updates"
    assert not list(delta.rglob("*.pem")) and not list(delta.rglob("*.root.json"))
    assert [p.name for p in (delta / "targets").iterdir()] == [mac.MAC]
    shutil.copytree(delta, c.repository, dirs_exist_ok=True)
    (tmp_path / "client").mkdir()
    with serve(c.repository) as (origin, _):
        client = Updater(
            str(tmp_path / "client"),
            origin + "/metadata/",
            bootstrap=(c.public / "root.json").read_bytes(),
        )
        client.refresh()
        for platform in ["windows-x64", "linux-x64", mac.MAC]:
            target = client.get_targetinfo(platform + "/launcher.zip")
            assert target.custom["version"] == (
                "1.1.0" if platform == mac.MAC else "1.0.0"
            )
        assert target.custom["github_asset_url"].endswith(
            "launcher-v1.1.0/" + c.archive.name
        )
        assert target.hashes["sha256"] == c.digest
    with pytest.raises(FileExistsError):
        _launcher(c)


def test_one_timestamp_releases_all_platforms_from_mac_delta(tmp_path, mac_channel):
    c = mac_channel
    _launcher(c)
    channel = tmp_path / "full-channel"
    shutil.copytree(c.out / "cdn/updates", channel)
    root = c.public / "root.json"
    shutil.copyfile(root, channel / "metadata/1.root.json")
    version = c.values["version"]
    archives = {mac.MAC: c.archive}
    for platform in ("windows-x64", "linux-x64"):
        archive = tmp_path / f"OmkalityCraft-{version}-{platform}.zip"
        entry = bundle_entrypoint(platform)
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(entry, platform.encode())
        publish_update(
            channel,
            c.keys,
            archive,
            version,
            entry,
            platform=platform,
            trusted_root_sha256=c.values["tuf_root_sha256"],
        )
        archives[platform] = archive

    # Stage only new files. A client must see the old release until the final switch.
    metadata = c.repository / "metadata"
    for path in (channel / "metadata").glob("*.json"):
        if path.name not in {"1.root.json", "timestamp.json"}:
            shutil.copyfile(path, metadata / path.name)
    shutil.copytree(channel / "targets", c.repository / "targets", dirs_exist_ok=True)
    cache = tmp_path / "client"
    cache.mkdir()
    with serve(c.repository) as (origin, _):
        for expected in ("1.0.0", version):
            if expected == version:
                shutil.copyfile(
                    channel / "metadata/timestamp.json", metadata / "timestamp.json"
                )
            client = Updater(
                str(cache), origin + "/metadata/", bootstrap=root.read_bytes()
            )
            client.refresh()
            for platform, archive in archives.items():
                target = client.get_targetinfo(platform + "/launcher.zip")
                assert target.custom["version"] == expected
                if expected == version:
                    assert target.custom["entrypoint"] == bundle_entrypoint(platform)
                    assert target.hashes["sha256"] == sha256_file(archive)
    assert not (c.keys / "root.pem").exists()


@pytest.mark.parametrize(
    "reason",
    [
        "root",
        "dirty",
        "loopback",
        "missing_step",
        "approval",
        "zip",
        "missing_key",
        "wrong_key",
        "timestamp",
        "horizon",
        "root_pin",
    ],
)
def test_failed_launcher_release_exports_nothing(mac_channel, reason):
    c = mac_channel
    if reason == "root":
        (c.public / "root.json").write_bytes(b"other")
    if reason == "root_pin":
        c.values["tuf_root_sha256"] = None
    if reason == "dirty":
        c.values["dirty"] = True
    if reason == "loopback":
        c.values["kind"] = "loopback"
    if reason == "missing_step":
        c.values["checks"].pop()
    if reason == "approval":
        c.digest = "b" * 64
    if reason == "zip":
        c.archive.write_bytes(b"other")
    if reason == "missing_key":
        (c.keys / "targets.pem").unlink()
    if reason == "wrong_key":
        shutil.copyfile(c.keys / "snapshot.pem", c.keys / "targets.pem")
    if reason == "timestamp":
        (c.public / "timestamp.json").unlink()
    if reason == "horizon":
        c.values["minimum_pack_generations"]["horizon"] = 1
    c.report.write_text(json.dumps(c.values))
    keys = {p.name: p.read_bytes() for p in c.keys.iterdir()}
    with pytest.raises((ValueError, FileNotFoundError, tuf_errors.RepositoryError)):
        _launcher(c)
    assert not c.out.exists()
    assert {p.name: p.read_bytes() for p in c.keys.iterdir()} == keys


def test_signed_horizon_keeps_only_the_mac_files_and_manifest(mac_horizon):
    c = mac_horizon
    before = c.trust.read_bytes()
    _game(c)
    release_dir = c.out / "cdn/releases/horizon" / mac.MAC
    data = (release_dir / "manifest.json").read_bytes()
    result = read_release(data, json.loads(before))
    assert c.trust.read_bytes() == before
    assert result.generation == 1 and result.platform == mac.MAC
    assert len(result.files) == 5
    for f in result.files:
        assert sha256_file(release_dir / "files" / f.path) == f.sha256
    assert sorted(p.name for p in release_dir.iterdir()) == ["files", "manifest.json"]
    (c.public / f"{mac.MAC}.json").write_bytes(data)
    with pytest.raises(ValueError, match="generation"):
        _game(c)


@pytest.mark.parametrize(
    "reason", ["missing", "untrusted", "server", "hidden", "inside", "profile"]
)
def test_horizon_rejects_wrong_keys_or_payloads(mac_horizon, reason):
    c = mac_horizon
    if reason == "missing":
        c.key_file.unlink()
    if reason == "untrusted":
        c.key_file.unlink()
        signing_key(c.key_file, c.key_file.parent / "other.json")
    if reason == "server":
        (c.source / "launch.json").write_text('{"server":"127.0.0.1:26843"}')
    if reason == "hidden":
        (c.source / "files/horizon/.DS_Store").touch()
    if reason == "inside":
        c.key_file = c.key_file.rename(c.source / "files/horizon/secret")
    if reason == "profile":
        shutil.copyfile(c.public / "windows-x64.json", c.public / "linux-x64.json")
    with pytest.raises((ValueError, ReleaseError, FileNotFoundError)):
        _game(c)
    if reason == "missing":
        assert not c.key_file.exists()
    assert not c.out.exists()
