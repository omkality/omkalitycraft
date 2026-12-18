"""Exercise partial GitHub, CDN and Latest updates without a public endpoint."""

import io
from dataclasses import replace
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest

from launcher.releases import sha256_file
from scripts.release import (
    launcher_delivery as delivery,
    launcher_github as gh,
)
from scripts.release.launcher_channel import accepted, sign
from scripts.release.record_deployment import Deployment
from tests.fixtures.unit.release.launcher_set import (
    FakeGitHub,
    release_set_fixture,  # noqa: F401
)


def test_partial_download_never_accepted_and_retry_rebuilds_aliases(
    release_set, monkeypatch
):
    s = release_set
    git = FakeGitHub(s.item)
    monkeypatch.setattr(gh, "_upload", FakeGitHub.upload)
    gh.draft(git, s.item, s.files)
    assets = git.release["assets"]
    for index, asset in enumerate(assets):
        asset["id"] = index
    output = s.work / "download"
    monkeypatch.setattr(gh, "urlopen", Mock(return_value=io.BytesIO(b"short")))
    with pytest.raises(ValueError, match="digest"):
        gh.fetch_assets(git, s.item, output)
    assert not output.exists()

    def download(request, timeout):
        assert timeout > 0
        index = int(request.full_url.split("/")[-1])
        return (s.files / assets[index]["name"]).open("rb")

    monkeypatch.setattr(gh, "urlopen", download)
    gh.fetch_assets(git, s.item, output)
    assert gh.verify_set(s.item, output) == accepted(s.item, s.work)


@pytest.mark.parametrize("release_set", ["1.2.3-dev.1"], indirect=True)
def test_preview_preserves_latest_timestamp_and_deployment(release_set, monkeypatch):
    s = release_set
    git = FakeGitHub(s.item)
    git.latest = {"id": 123}
    monkeypatch.setattr(gh, "_upload", FakeGitHub.upload)
    gh.draft(git, s.item, s.files)
    stamp = s.channel.repository / "metadata/timestamp.json"
    initial = sha256_file(stamp)
    monkeypatch.setattr(delivery, "_remote_stamp", lambda _: sha256_file(stamp))
    monkeypatch.setattr(delivery, "check_packs", Mock())
    monkeypatch.setattr(delivery, "direct_links", Mock())
    with pytest.raises(ValueError):
        delivery.publish(git, s.item, s.work, s.channel.repository)
    delivery.publish(git, s.item, s.work, None)
    with pytest.raises(ValueError):
        delivery.finish(git, s.item, s.work, confirmed_upgrades=True)
    assert git.latest == {"id": 123} and sha256_file(stamp) == initial
    assert git.writes[-1] == (
        "PATCH",
        "releases/1",
        {"draft": False, "prerelease": True, "make_latest": "false"},
    )
    assert len(git.writes) == 2


def test_resume_after_publication_origin_and_latest_failures(release_set, monkeypatch):
    s = release_set
    git = FakeGitHub(s.item)
    git.latest = {"id": 42}
    monkeypatch.setattr(gh, "_upload", FakeGitHub.upload)
    gh.draft(git, s.item, s.files)
    repo = s.channel.repository
    stamp = repo / "metadata/timestamp.json"
    initial = sha256_file(stamp)
    monkeypatch.setattr(delivery, "check_packs", Mock())
    monkeypatch.setattr(delivery, "_remote_stamp", lambda _: sha256_file(stamp))
    monkeypatch.setattr(delivery, "direct_links", Mock(side_effect=TimeoutError))
    monkeypatch.setattr(delivery, "origin_files", Mock(side_effect=TimeoutError))
    record = Mock(return_value=12)
    monkeypatch.setattr(delivery, "record", record)
    with pytest.raises(FileNotFoundError):
        delivery.publish(git, s.item, s.work, repo)
    assert git.release["draft"]
    sign(s.item, s.work, s.channel.keys)
    with pytest.raises(TimeoutError):
        delivery.publish(git, s.item, s.work, repo)
    assert sha256_file(stamp) == initial and not git.release["draft"]
    monkeypatch.setattr(delivery, "direct_links", Mock())
    with pytest.raises(TimeoutError):
        delivery.publish(git, s.item, s.work, repo)
    assert sha256_file(stamp) == initial
    monkeypatch.setattr(delivery, "origin_files", Mock())
    delivery.publish(git, s.item, s.work, repo)
    assert sha256_file(stamp) != initial and git.latest == {"id": 42}
    assert len(git.writes) == 2
    with pytest.raises(ValueError):
        delivery.finish(git, s.item, s.work, confirmed_upgrades=False)
    deployment = Deployment(
        "launcher-stable",
        s.item.commit,
        "launcher",
        s.item.version,
        accepted(s.item, s.work),
    )
    monkeypatch.setattr(
        delivery,
        "verify_launcher",
        Mock(return_value=replace(deployment, revision="b" * 40)),
    )
    with pytest.raises(ValueError, match="identity"):
        delivery.finish(git, s.item, s.work, confirmed_upgrades=True)
    assert git.latest == {"id": 42}
    monkeypatch.setattr(delivery, "verify_launcher", Mock(return_value=deployment))
    monkeypatch.setattr(
        delivery, "direct_links", Mock(side_effect=[None, TimeoutError])
    )
    with pytest.raises(TimeoutError):
        delivery.finish(git, s.item, s.work, confirmed_upgrades=True)
    record.assert_not_called()
    monkeypatch.setattr(delivery, "direct_links", Mock())
    assert delivery.finish(git, s.item, s.work, confirmed_upgrades=True) == 12
    assert len(git.writes) == 3 and git.latest["id"] == 1
    record.assert_called_once_with(git, deployment)


def test_follow_only_the_exact_latest_alias(release_set, monkeypatch):
    s = release_set
    client = Mock()

    def redirect(url, timeout):
        name = url.split("/")[-1]
        target = f"{delivery.GITHUB_RELEASES}{s.item.tag}/{name}"
        raise HTTPError(url, 302, "", {"Location": target}, None)

    client.github._opener.open = redirect
    client._github_asset = lambda url, size: [
        (s.files / url.split("/")[-1]).read_bytes()
    ]
    monkeypatch.setattr(delivery, "PortableFetcher", Mock(return_value=client))
    delivery.direct_links(s.item, s.work, latest=True)
    client.github._opener.open = Mock(
        side_effect=HTTPError("", 302, "", {"Location": "https://other.invalid"}, None)
    )
    with pytest.raises(ValueError, match="Latest"):
        delivery.direct_links(s.item, s.work, latest=True)
    client._github_asset = lambda *args: [b"old"]
    with pytest.raises(ValueError, match="digest"):
        delivery.direct_links(s.item, s.work)


def test_check_all_enabled_packs_and_tolerate_an_optional_mirror_failure(
    release_set, monkeypatch, capsys
):
    item = release_set.item
    policy = replace(item.policy, download_mirrors=["https://mirror.example.org"])
    item = replace(item, policy=policy)
    client = Mock()
    manifest = client.fetch.return_value
    manifest.files = [Mock(sha256="a" * 64, size=1)]
    mirror = Mock(base_url=policy.download_mirrors[0])
    mirror._opener.open.side_effect = TimeoutError
    monkeypatch.setattr(delivery, "ReleaseClient", Mock(return_value=client))
    monkeypatch.setattr(delivery, "DraslClient", Mock(return_value=mirror))
    delivery.check_packs(item)
    assert {call.args for call in client.fetch.call_args_list} == {
        (pack, platform)
        for platform in delivery.PLATFORMS
        for pack in policy.minimum_pack_generations
        if (pack, platform) != ("horizon", "macos-arm64")
    }
    assert manifest.require_launcher.call_count == 11
    assert "остаётся основной CDN" in capsys.readouterr().out
    client.fetch.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        delivery.check_packs(item)


def test_staged_origin_must_serve_each_immutable_zip(release_set, monkeypatch):
    s = release_set
    sign(s.item, s.work, s.channel.keys)
    final = delivery.verify_signed(s.item, s.work, accepted(s.item, s.work))
    origin = s.item.policy.origin
    remote = Mock(base_url=origin)
    bad = False

    def open_object(url, timeout):
        path = url.removeprefix(origin + "/updates/")
        assert timeout > 0 and not path.endswith("timestamp.json")
        if bad and "/macos-arm64/" in path:
            return io.BytesIO(b"short")
        return (s.work / "signed" / path).open("rb")

    remote._opener.open = open_object
    monkeypatch.setattr(delivery, "DraslClient", Mock(return_value=remote))
    delivery.origin_files(s.item, final)
    bad = True
    with pytest.raises(ValueError, match="ZIP mismatch"):
        delivery.origin_files(s.item, final)


def test_check_platform_floors_against_the_same_policy_as_the_zip(
    release_set, monkeypatch
):
    item = release_set.item
    overrides = {p: {"horizon": 2} for p in ("windows-x64", "linux-x64")}
    policy = replace(item.policy, horizon_macos=True, platform_minimums=overrides)
    client = Mock()
    client.fetch.return_value.files = []
    ctor = Mock(return_value=client)
    monkeypatch.setattr(delivery, "ReleaseClient", ctor)
    delivery.check_packs(replace(item, policy=policy))
    assert client.fetch.call_count == 12
    assert len(ctor.call_args_list) == len(delivery.PLATFORMS)
    for platform, call in zip(delivery.PLATFORMS, ctor.call_args_list, strict=True):
        expected = policy.deployment(platform)["minimum_pack_generations"]
        assert call.kwargs["minimum_generations"] == expected
        assert expected["horizon"] == (1 if platform == "macos-arm64" else 2)
    assert policy.minimum_pack_generations["horizon"] == 1
    assert (
        item.identity
        != replace(
            item, policy=replace(item.policy, platform_minimums=overrides)
        ).identity
    )
    for changes in (
        {"other": {"horizon": 2}},
        {"windows-x64": {"other": 2}},
        {"macos-arm64": {"horizon": 2}},
        {"linux-x64": {"dj2": False}},
        {"windows-x64": {"horizon": 1}},
    ):
        floors = {**item.policy.minimum_pack_generations, "horizon": 2}
        with pytest.raises(ValueError):
            replace(
                item.policy, minimum_pack_generations=floors, platform_minimums=changes
            )
