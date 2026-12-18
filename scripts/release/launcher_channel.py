"""Offline TUF staging and a single, restartable switch on the origin filesystem."""

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from packaging.version import Version
from tuf.api.metadata import Metadata, TargetFile

from launcher.paths import bundle_entrypoint
from launcher.releases import sha256_file
from launcher.update.update_sources import GITHUB_RELEASES
from omk.distribution.updates import (
    _publication_lock,
    _publish_bytes,
    _sync_directory,
    publish_update,
)
from scripts.release.candidate import Candidate, verify_set
from scripts.release.launcher_native import acceptance
from scripts.release.record_deployment import PLATFORMS
from scripts.release.stage_macos import _copy_channel, _new_output

STAMP = "timestamp.json"


@dataclass(frozen=True)
class Channel:
    """Verified immutable metadata, including the sole client-visible commit point."""

    metadata: dict[str, bytes]
    targets: dict[str, TargetFile]
    counter: int

    @property
    def stamp(self) -> str:
        """Fingerprint the exact timestamp bytes used to authorize this transition."""
        return hashlib.sha256(self.metadata[STAMP]).hexdigest()


def read_channel(item: Candidate, root: bytes, metadata: Path) -> Channel:
    """Verify signatures, versions, expiry and hash links from an independently pinned root."""
    item.policy.check_root(root)
    trust = Metadata.from_bytes(root)
    contents = {}
    link = None
    counter = 0
    for role in ("timestamp", "snapshot", "targets"):
        name = f"{link.version}.{role}.json" if link else STAMP
        contents[name] = data = (metadata / name).read_bytes()
        doc = Metadata.from_bytes(data)
        if doc.signed.type != role or doc.signed.is_expired():
            raise ValueError(f"Expired or invalid {role}")
        trust.verify_delegate(role, doc)
        if link:
            if (
                not link.hashes
                or "sha256" not in link.hashes
                or not link.length
                or doc.signed.version != link.version
            ):
                raise ValueError(f"Missing digest or inconsistent {role} version")
            link.verify_length_and_hashes(data)
        counter = max(counter, doc.signed.version)
        if role == "timestamp":
            link = doc.signed.snapshot_meta
        elif role == "snapshot":
            if set(doc.signed.meta) != {"targets.json"}:
                raise ValueError("Unexpected snapshot layout")
            link = doc.signed.meta["targets.json"]
    if doc.signed.delegations or not all(
        f"{p}/launcher.zip" in doc.signed.targets for p in PLATFORMS
    ):
        raise ValueError("Incomplete or delegated launcher channel")
    return Channel(contents, dict(doc.signed.targets), counter)


def accepted(item: Candidate, work: Path) -> dict[str, str]:
    """Bind all manual checks to the exact 12 verified assets before signing or publication."""
    digests = verify_set(item, work / "assets")
    for platform, digest in digests.items():
        report = work / "receipts" / f"{platform}.json"
        if json.loads(report.read_bytes()) != acceptance(item, platform, digest):
            raise ValueError(f"Unconfirmed native checks for {platform}")
    return digests


def _forward(item: Candidate, previous: Channel) -> None:
    if item.preview or any(
        Version(item.version)
        <= Version(previous.targets[f"{p}/launcher.zip"].custom["version"])
        for p in PLATFORMS
    ):
        raise ValueError("Only a newer stable version can change the channel")


def _description(item: Candidate, previous: Channel) -> dict:
    return {
        "version": item.version,
        "identity": item.identity,
        "previous_timestamp_sha256": previous.stamp,
    }


def _verify_delta(
    item: Candidate,
    stage: Path,
    root: bytes,
    previous: Channel,
    digests: dict[str, str],
) -> Channel:
    _forward(item, previous)
    if json.loads((stage / "transition.json").read_bytes()) != _description(
        item, previous
    ):
        raise ValueError("Wrong baseline or candidate")
    final = read_channel(item, root, stage / "metadata")
    if Metadata.from_bytes(
        final.metadata[STAMP]
    ).signed.version <= previous.counter or any(
        not name.startswith(f"{final.counter}.")
        for name in final.metadata
        if name != STAMP
    ):
        raise ValueError("Stale TUF generation")
    expected = previous.targets.copy()
    for platform in PLATFORMS:
        digest = digests[platform]
        target = final.targets[f"{platform}/launcher.zip"]
        if target.hashes != {"sha256": digest} or target.custom != {
            "version": item.version,
            "entrypoint": bundle_entrypoint(platform),
            "github_asset_url": f"{GITHUB_RELEASES}{item.tag}/{item.filename(platform)}",
        }:
            raise ValueError("Signed target differs from the accepted release")
        with (stage / f"targets/{platform}/{digest}.launcher.zip").open("rb") as source:
            target.verify_length_and_hashes(source)
        expected[target.path] = target
    if expected != final.targets:
        raise ValueError("Unrelated TUF targets changed")
    return final


def baseline(item: Candidate, public: Path) -> Channel:
    """Validate a saved public snapshot without opening any private material."""
    with TemporaryDirectory() as work:
        _copy_channel(public, Path(work))
        return read_channel(
            item, (public / "root.json").read_bytes(), Path(work) / "metadata"
        )


def sign(item: Candidate, work: Path, keys: Path) -> None:
    """Use only the three existing local signers. Export no root or intermediate generations."""
    public = work / "public"
    previous = baseline(item, public)
    _forward(item, previous)
    digests = accepted(item, work)
    with (
        _new_output(work / "signed") as stage,
        TemporaryDirectory(dir=work) as temporary,
    ):
        repository = Path(temporary) / "updates"
        _copy_channel(public, repository)
        root = (public / "root.json").read_bytes()
        if read_channel(item, root, repository / "metadata").stamp != previous.stamp:
            raise ValueError("Baseline changed during staging")
        for platform in PLATFORMS:
            archive = work / "assets" / item.filename(platform)
            publish_update(
                repository,
                keys,
                archive,
                item.version,
                bundle_entrypoint(platform),
                platform=platform,
                github_asset_url=f"{GITHUB_RELEASES}{item.tag}/{archive.name}",
                trusted_root_sha256=item.policy.tuf_root_sha256,
            )
        final = read_channel(item, root, repository / "metadata")
        (stage / "metadata").mkdir()
        for name, data in final.metadata.items():
            (stage / "metadata" / name).write_bytes(data)
        (repository / "targets").rename(stage / "targets")
        (stage / "transition.json").write_text(
            json.dumps(_description(item, previous)), encoding="utf-8"
        )
        _verify_delta(item, stage, root, previous, digests)


def verify_signed(item: Candidate, work: Path, digests: dict[str, str]) -> Channel:
    """Revalidate the staged delta after transport, without access to the keys."""
    public = work / "public"
    return _verify_delta(
        item,
        work / "signed",
        (public / "root.json").read_bytes(),
        baseline(item, public),
        digests,
    )


def _place(source: Path, destination: Path, digest: str) -> None:
    """Install complete immutable bytes only. Refuse collisions, even after a crash."""
    destination.parent.mkdir(exist_ok=True, parents=True)
    if not destination.exists():
        with NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
            temp = Path(handle.name)
            try:
                with source.open("rb") as stream:
                    shutil.copyfileobj(stream, handle)
                handle.flush()
                os.fsync(handle.fileno())
                handle.close()
                if sha256_file(temp) != digest:
                    raise ValueError("Staged bytes changed")
                temp.chmod(0o644)
                os.link(temp, destination)
            finally:
                handle.close()
                temp.unlink(missing_ok=True)
    if destination.is_symlink() or sha256_file(destination) != digest:
        raise ValueError("Immutable publication collision")
    _sync_directory(destination.parent)


def activate(
    item: Candidate, work: Path, repository: Path, probe: Callable[[Channel], None]
) -> None:
    """Publish to a mounted origin. Validate external sources under lock before switching once."""
    digests = accepted(item, work)
    previous = baseline(item, work / "public")
    stage = work / "signed"
    final = _verify_delta(
        item, stage, (work / "public/root.json").read_bytes(), previous, digests
    )
    metadata = repository / "metadata"
    root = metadata / "1.root.json"
    if not repository.is_dir() or not root.is_file():
        raise ValueError("An existing launcher repository is required")
    with _publication_lock(repository):
        if set(metadata.glob("*.root.json")) != {root}:
            raise ValueError("Rotated root, review the channel")
        live = read_channel(item, root.read_bytes(), metadata)
        if live.stamp not in {previous.stamp, final.stamp}:
            raise ValueError("Concurrent publication or stale timestamp")
        for platform, digest in digests.items():
            relative = f"targets/{platform}/{digest}.launcher.zip"
            _place(stage / relative, repository / relative, digest)
        _sync_directory(repository / "targets")
        for name, data in final.metadata.items():
            if name != STAMP:
                _place(
                    stage / "metadata" / name,
                    metadata / name,
                    hashlib.sha256(data).hexdigest(),
                )
        probe(final)
        if (
            live.stamp != sha256_file(metadata / STAMP)
            or sha256_file(root) != item.policy.tuf_root_sha256
        ):
            raise ValueError("The live channel changed during verification")
        # A long CDN probe must not allow expired metadata to go live.
        if any(
            Metadata.from_bytes(data).signed.is_expired()
            for data in final.metadata.values()
        ):
            raise ValueError("Staged metadata expired during verification")
        if live.stamp != final.stamp:
            _publish_bytes(metadata / STAMP, final.metadata[STAMP])
            _sync_directory(metadata)
        if read_channel(item, root.read_bytes(), metadata).stamp != final.stamp:
            raise ValueError("Unexpected active channel")
