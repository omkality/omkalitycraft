"""Explicit owner-only promotion, with separate pre-release and verified Latest paths."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urljoin

from launcher.download_mirrors import object_url
from launcher.install import ReleaseClient
from launcher.releases import sha256_file
from launcher.update.update_sources import GITHUB_RELEASE_PAGE, GITHUB_RELEASES
from launcher.updater import PortableFetcher
from omk.accounts.drasl import DraslClient
from scripts.release.candidate import TRUST, Candidate
from scripts.release.launcher_channel import (
    STAMP,
    Channel,
    accepted,
    activate,
    baseline,
    verify_signed,
)
from scripts.release.launcher_github import checked_release, verify_ref
from scripts.release.record_deployment import PLATFORMS, GitHub, record, verify_launcher
from scripts.release.stage_macos import _fetch


def check_packs(item: Candidate) -> None:
    """Check all enabled signed manifests. Extra game mirrors are best-effort only."""
    policy = item.policy
    client = ReleaseClient(
        policy.origin,
        json.loads(TRUST.read_bytes()),
        minimum_generations=policy.minimum_pack_generations,
    )
    sample = None
    for platform in PLATFORMS:
        for pack in policy.deployment(platform)["minimum_pack_generations"]:
            release = client.fetch(pack, platform)
            release.require_launcher(item.version)
            if sample is None:
                sample = next(
                    (f for f in release.files if 0 < f.size <= 256 * 1024), None
                )
    for index, url in enumerate(policy.download_mirrors):
        mirror = DraslClient(url, timeout=5)
        ok = False
        if sample:
            try:
                with mirror._opener.open(
                    object_url(mirror, sample.sha256), timeout=5
                ) as response:
                    ok = (
                        hashlib.sha256(response.read(sample.size + 1)).hexdigest()
                        == sample.sha256
                    )
            except OSError:
                pass
        print(
            f"Зеркало сборок {index + 1}",
            "образец проверен" if ok else "образец недоступен, остаётся основной CDN",
        )


def _latest_redirect(github: DraslClient, name: str, expected: str) -> None:
    url = f"{GITHUB_RELEASE_PAGE}/latest/download/{name}"
    try:
        with github._opener.open(url, timeout=30):
            raise ValueError("Expected a versioned Latest redirect")
    except HTTPError as exc:
        exc.close()
        if (
            exc.code not in {301, 302, 303, 307, 308}
            or urljoin(url, exc.headers.get("Location", "")) != expected
        ):
            raise ValueError("Latest points to another version") from None


def direct_links(item: Candidate, work: Path, *, latest: bool = False) -> None:
    """Hash every ZIP from the public GitHub download URLs with the launcher redirect policy."""
    with TemporaryDirectory() as temp:
        fetcher = PortableFetcher(item.policy.origin, Path(temp), lambda _: None)
        for platform in PLATFORMS:
            name = (
                f"OmkalityCraft-{platform}.zip" if latest else item.filename(platform)
            )
            prefix = f"{GITHUB_RELEASES}{item.tag}/"
            if latest:
                _latest_redirect(fetcher.github, name, prefix + name)
            archive = work / "assets" / name
            digest = hashlib.sha256()
            for chunk in fetcher._github_asset(prefix + name, archive.stat().st_size):
                digest.update(chunk)
            if digest.hexdigest() != sha256_file(archive):
                raise ValueError(f"{name} public digest differs")


def _remote_stamp(item: Candidate) -> str:
    return hashlib.sha256(
        _fetch(DraslClient(item.policy.origin), "/updates/metadata/timestamp.json")
    ).hexdigest()


def origin_files(item: Candidate, final: Channel) -> None:
    """Require the actual bytes of immutable metadata and every fallback ZIP over HTTPS."""
    client = DraslClient(item.policy.origin)
    for name, data in final.metadata.items():
        if name != STAMP and _fetch(client, f"/updates/metadata/{name}") != data:
            raise ValueError("Origin does not serve the staged metadata")
    for platform in PLATFORMS:
        target = final.targets[f"{platform}/launcher.zip"]
        expected = target.hashes["sha256"]
        path = f"/updates/targets/{platform}/{expected}.launcher.zip"
        digest = hashlib.sha256()
        length = 0
        with client._opener.open(client.base_url + path, timeout=60) as response:
            while chunk := response.read(1024 * 1024):
                length += len(chunk)
                if length > target.length:
                    raise ValueError("Oversized origin ZIP")
                digest.update(chunk)
        if length != target.length or digest.hexdigest() != expected:
            raise ValueError("Origin ZIP mismatch")


def _publish(git: GitHub, item: Candidate, work: Path, allowed: set[str]) -> None:
    check_packs(item)
    release = checked_release(git, item, work / "assets")
    if _remote_stamp(item) not in allowed:
        raise ValueError("CDN timestamp no longer matches")
    if release["draft"]:
        result = git.request(
            "PATCH",
            f"releases/{release['id']}",
            {"draft": False, "prerelease": item.preview, "make_latest": "false"},
        )
        if result["draft"] or result["prerelease"] != item.preview:
            raise ValueError("Unexpected GitHub publication result")
    direct_links(item, work)


def publish(git: GitHub, item: Candidate, work: Path, repository: Path | None) -> None:
    """Publish without Latest. Optionally install and switch on the mounted CDN."""
    if item.preview and repository is not None:
        raise ValueError("Preview cannot use the stable repository")
    digests = accepted(item, work)
    previous = baseline(item, work / "public")
    if item.preview:
        latest = git.request("GET", "releases/latest")["id"]
        _publish(git, item, work, {previous.stamp})
        if (
            git.request("GET", "releases/latest")["id"] != latest
            or _remote_stamp(item) != previous.stamp
        ):
            raise ValueError("Stable channel moved during preview")
        return
    final = verify_signed(item, work, digests)
    _publish(git, item, work, {previous.stamp, final.stamp})
    if repository is not None:
        switch(git, item, work, repository)


def switch(git: GitHub, item: Candidate, work: Path, repository: Path) -> None:
    """Check the published release on the origin. No GitHub write credentials are needed."""
    if item.preview or checked_release(git, item, work / "assets")["draft"]:
        raise ValueError("Only a public stable release may be activated")
    previous = baseline(item, work / "public")
    final = verify_signed(item, work, accepted(item, work))
    direct_links(item, work)

    def probe(channel: Channel) -> None:
        origin_files(item, channel)
        if checked_release(git, item, work / "assets")["draft"] or _remote_stamp(
            item
        ) not in {previous.stamp, channel.stamp}:
            raise ValueError("Publication changed during origin verification")

    activate(item, work, repository, probe)
    if _remote_stamp(item) != final.stamp:
        raise ValueError(
            "New timestamp not visible yet. Retry with the same signed set."
        )


def finish(
    git: GitHub, item: Candidate, work: Path, *, confirmed_upgrades: bool
) -> int:
    """Promote only an active stable version after the owner checked upgrades on every OS."""
    if item.preview or not confirmed_upgrades:
        raise ValueError("Confirm the three post-activation portable upgrades")
    digests = accepted(item, work)
    final = verify_signed(item, work, digests)
    release = checked_release(git, item, work / "assets")
    if release["draft"] or _remote_stamp(item) != final.stamp:
        raise ValueError("Expected the accepted release on the active channel")
    direct_links(item, work)
    origin_files(item, final)
    deployment = verify_launcher(
        git, item.policy.origin, work / "public/root.json", item.version
    )
    if deployment.revision != item.commit or deployment.digests != digests:
        raise ValueError("Active release identity changed")
    verify_ref(git, item)
    if _remote_stamp(item) != final.stamp:
        raise ValueError("Channel moved before Latest")
    if git.request("GET", "releases/latest")["id"] != release["id"]:
        git.request("PATCH", f"releases/{release['id']}", {"make_latest": "true"})
    direct_links(item, work, latest=True)
    if (
        git.request("GET", "releases/latest")["id"] != release["id"]
        or _remote_stamp(item) != final.stamp
    ):
        raise ValueError("Published Latest or channel differs")
    return record(git, deployment)
