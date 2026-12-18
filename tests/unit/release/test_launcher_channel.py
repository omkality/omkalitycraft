"""Sign and switch only disposable TUF repositories. Exercise real updater reads."""

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
from tuf.api import exceptions
from tuf.ngclient import Updater

from launcher.releases import sha256_file
from scripts.release import launcher_channel as channel
from scripts.release.launcher import dry_run
from scripts.release.record_deployment import PLATFORMS
from tests.fixtures.http import serve
from tests.fixtures.unit.release.launcher_set import release_set_fixture  # noqa: F401


def test_single_timestamp_after_complete_staging_and_offline_dry_run(
    release_set, monkeypatch
):
    s = release_set
    repo = s.channel.repository
    initial = sha256_file(repo / "metadata/timestamp.json")
    dry_run(s.item, s.work)
    assert not (s.work / "signed").exists()
    channel.sign(s.item, s.work, s.channel.keys)
    dry_run(s.item, s.work)
    final = channel.verify_signed(s.item, s.work, channel.accepted(s.item, s.work))
    assert {p.name for p in (s.work / "signed/metadata").iterdir()} == {
        "6.targets.json",
        "6.snapshot.json",
        "timestamp.json",
    }
    assert not (s.channel.keys / "root.pem").exists()
    assert initial == sha256_file(repo / "metadata/timestamp.json") != final.stamp
    write = Mock(wraps=channel._publish_bytes)
    monkeypatch.setattr(channel, "_publish_bytes", write)

    def inspect(metadata):
        assert sha256_file(repo / "metadata/timestamp.json") == initial
        for platform in PLATFORMS:
            archive = s.files / s.item.filename(platform)
            assert sha256_file(
                repo / f"targets/{platform}/{sha256_file(archive)}.launcher.zip"
            ) == sha256_file(archive)
        assert metadata.stamp == final.stamp

    channel.activate(s.item, s.work, repo, inspect)
    channel.activate(s.item, s.work, repo, lambda _: None)
    assert write.call_count == 1 and write.call_args.args[0].name == "timestamp.json"
    assert sha256_file(repo / "metadata/timestamp.json") == final.stamp
    with serve(repo) as (origin, _):
        updater = Updater(
            str(s.work / "cache"),
            origin + "/metadata/",
            target_base_url=origin + "/targets/",
            bootstrap=s.root.read_bytes(),
        )
        updater.refresh()
        for platform in PLATFORMS:
            target = updater.get_targetinfo(f"{platform}/launcher.zip")
            assert target.custom["version"] == s.item.version
            dest = s.work / f"{platform}.zip"
            updater.download_target(target, str(dest))
            assert sha256_file(dest) == sha256_file(s.files / s.item.filename(platform))


@pytest.mark.parametrize(
    "failure", ["key", "stale", "receipt", "target", "expired", "signature"]
)
def test_failed_signing_does_not_leave_an_export(release_set, failure):
    s = release_set
    if failure == "key":
        (s.channel.keys / "snapshot.pem").unlink()
    if failure == "receipt":
        (s.receipts / "windows-x64.json").write_text("{}")
    if failure == "stale":
        s.item = replace(s.item, version="0.0.1")
    if failure == "target":
        (s.files / s.item.filename("linux-x64")).unlink()
    if failure in ("expired", "signature"):
        stamp = s.channel.public / "timestamp.json"
        doc = json.loads(stamp.read_bytes())
        if failure == "expired":
            doc["signed"]["expires"] = "2000-01-01T00:00:00Z"
        else:
            doc["signatures"][0]["sig"] = "00" * 64
        stamp.write_text(json.dumps(doc))
    with pytest.raises((OSError, ValueError, exceptions.RepositoryError)):
        channel.sign(s.item, s.work, s.channel.keys)
    assert not (s.work / "signed").exists()
    assert not (s.channel.keys / "root.pem").exists()
    if failure == "key":
        assert not (s.channel.keys / "snapshot.pem").exists()


@pytest.mark.parametrize("break_at", [1, 3, 4, 5, 6])
def test_retry_partial_install_and_unreachable_origin(
    release_set, monkeypatch, break_at
):
    s = release_set
    repo = s.channel.repository
    stamp = repo / "metadata/timestamp.json"
    initial = stamp.read_bytes()
    channel.sign(s.item, s.work, s.channel.keys)
    place = channel._place
    step = 0

    def interrupted(*args):
        nonlocal step
        step += 1
        if step == break_at:
            raise TimeoutError
        if step < 6:
            place(*args)

    with monkeypatch.context() as patch:
        patch.setattr(channel, "_place", interrupted)
        with pytest.raises(TimeoutError):
            channel.activate(s.item, s.work, repo, interrupted)
    assert stamp.read_bytes() == initial
    channel.activate(s.item, s.work, repo, lambda _: None)
    assert stamp.read_bytes() != initial


def test_wrong_or_concurrent_timestamp_cannot_be_overwritten(release_set):
    s = release_set
    repo = s.channel.repository
    channel.sign(s.item, s.work, s.channel.keys)
    stamp = repo / "metadata/timestamp.json"

    def concurrent(_):
        stamp.write_bytes(b"concurrent")

    with pytest.raises(ValueError, match="changed"):
        channel.activate(s.item, s.work, repo, concurrent)
    assert stamp.read_bytes() == b"concurrent"


def test_reject_immutable_collision(release_set):
    s = release_set
    channel.sign(s.item, s.work, s.channel.keys)
    collision = s.channel.repository / "metadata/6.targets.json"
    collision.write_bytes(b"other")
    with pytest.raises(ValueError, match="collision"):
        channel.activate(s.item, s.work, s.channel.repository, lambda _: None)
    assert collision.read_bytes() == b"other"


@pytest.mark.parametrize("release_set", ["1.2.3-dev.1"], indirect=True)
def test_no_stable_channel_for_preview(release_set):
    s = release_set
    with pytest.raises(ValueError, match="stable"):
        channel.sign(s.item, s.work, s.channel.keys)
